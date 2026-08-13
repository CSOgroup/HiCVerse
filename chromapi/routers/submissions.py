"""
Community sample-submission endpoints.

Public:
  POST /complete  — "Complete with AI": fetch + map + vocab-snap a metadata row.
  POST /          — persist a pending submission.
Curator-only (X-Curator-Key header):
  GET  /          — list submissions (optionally by status).
  PATCH /{id}     — approve (append to curation CSV) / reject.

The AI endpoint is guarded three ways, matching the rest of the stack's shed-don't-queue
posture: a light concurrency semaphore, a per-IP + global daily cap, and a required
submitter email.
"""
import os
from typing import Literal

from fastapi import APIRouter, Header, HTTPException, Query, Request
from starlette.concurrency import run_in_threadpool

from config import COMPLETION_DAILY_LIMIT, CURATOR_API_KEY, SUBMISSION_PER_IP_DAILY
from core.access_log import client_ip
from core.limits import light_semaphore, run_guarded
from core.ratelimit import allow
from models.submission import CompleteRequest, SubmissionCreate
from services import completion, submissions

router = APIRouter(tags=["submissions"])

# --- daily limits, Redis-backed ---------------------------------------------------
#
# This was an in-memory dict guarded by a lock, which had two defects that cancelled
# the protection it looked like it provided:
#
#   1. It keyed on `request.client.host`, which behind Traefik is always the proxy.
#      So the "per-IP" cap was one shared bucket for the entire internet: twenty
#      requests from anybody disabled the feature for everybody.
#   2. The counter lived in the process. "Daily limit" really meant "limit per process
#      lifetime", so a restart — or a crash loop — reset the budget to zero.
#
# Both matter more once ANTHROPIC_API_KEY is set, because then the budget is money.
# core.ratelimit.allow() is the same Redis-backed primitive the export quota uses: it
# survives restarts, is shared across workers, and fails open if Redis is down.
_DAY_SECONDS = 86_400
_PER_IP_DAILY = int(os.environ.get("COMPLETION_PER_IP_DAILY") or "20")


async def _check_completion_limits(request: Request) -> None:
    """Per-IP then global daily caps for the AI completion endpoint.

    Per-IP is checked *first* on purpose. Each allow() call increments its counter, so
    checking global first would let a single abusive caller burn the shared budget on
    requests that were about to be rejected anyway. This way an abusive IP exhausts its
    own quota and stops consuming the global one.
    """
    ip = client_ip(request)

    if not await allow(ip, _PER_IP_DAILY, _DAY_SECONDS, scope="completion-ip"):
        raise HTTPException(
            status_code=429,
            detail="Per-user AI-completion limit reached. Try again tomorrow.",
        )

    if not await allow("global", COMPLETION_DAILY_LIMIT, _DAY_SECONDS, scope="completion-global"):
        raise HTTPException(
            status_code=503,
            detail="Daily AI-completion limit reached. Try again tomorrow.",
        )


async def _check_submission_limits(request: Request) -> None:
    """Daily per-IP cap on stored submissions.

    POST /submissions had no limit of any kind — no key, no rate limit, no concurrency
    guard — while /complete directly above it had all three. Behind Traefik's 50 req/s
    that is millions of attacker-controlled rows per day into SQLite, on a VM that is
    already short on disk. Submitting a sample is a rare, deliberate act; the cap only
    needs to be generous enough for an honest submitter correcting mistakes.
    """
    ip = client_ip(request)
    if not await allow(ip, SUBMISSION_PER_IP_DAILY, _DAY_SECONDS, scope="submission-ip"):
        raise HTTPException(
            status_code=429,
            detail="Daily submission limit reached. Try again tomorrow.",
        )


def _require_curator(x_curator_key: str | None) -> None:
    if not CURATOR_API_KEY:
        raise HTTPException(status_code=503, detail="Curator review is not configured on this server.")
    if x_curator_key != CURATOR_API_KEY:
        raise HTTPException(status_code=401, detail="Invalid or missing curator key.")


@router.post(
    "/complete",
    summary="Auto-complete sample metadata with AI",
    description=(
        "Given an accession (GEO GSE/GSM) and/or a free-text description, fetch any "
        "available repository metadata and map it onto the hicVerse schema, snapping "
        "categorical fields to the controlled vocabulary. Returns per-field value + "
        "provenance. Requires a submitter email; rate-limited."
    ),
)
async def complete(payload: CompleteRequest, request: Request):
    if not payload.submitter_email.strip():
        raise HTTPException(status_code=422, detail="A submitter email is required.")
    if not completion.is_available():
        raise HTTPException(status_code=503, detail="AI completion is not configured on this server.")

    await _check_completion_limits(request)

    return await run_guarded(
        light_semaphore,
        completion.complete_metadata,
        payload.accession,
        payload.description,
        payload.partial,
    )


@router.post(
    "",
    summary="Submit a sample for review",
    description="Persist a pending sample submission for curator review.",
)
async def create(payload: SubmissionCreate, request: Request):
    if not payload.submitter_email.strip():
        raise HTTPException(status_code=422, detail="A submitter email is required.")
    await _check_submission_limits(request)
    record = await run_in_threadpool(
        submissions.insert_submission,
        payload.submitter_email,
        payload.description,
        payload.fields,
        payload.provenance,
    )
    return {"status": "pending", "submission": record}


@router.get(
    "",
    summary="List submissions (curator only)",
    description="Return submissions, optionally filtered by status. Requires the curator key.",
)
async def list_all(
    status: Literal["pending", "approved", "rejected"] | None = Query(
        None, description="Filter by status: pending | approved | rejected"
    ),
    x_curator_key: str | None = Header(None),
):
    _require_curator(x_curator_key)
    return await run_in_threadpool(submissions.list_submissions, status)


@router.patch(
    "/{submission_id}",
    summary="Approve or reject a submission (curator only)",
    description=(
        "Set a submission's status. 'approved' also appends its fields to the curation "
        "CSV for the next atlas rebuild. Requires the curator key."
    ),
)
async def review(
    submission_id: int,
    status: Literal["approved", "rejected", "pending"] = Query(
        ..., description="approved | rejected | pending"
    ),
    x_curator_key: str | None = Header(None),
):
    _require_curator(x_curator_key)
    if status == "approved":
        record = await run_in_threadpool(submissions.approve_to_curation, submission_id)
    else:  # "rejected" | "pending" (status is validated to the Literal above)
        record = await run_in_threadpool(submissions.set_status, submission_id, status)

    if record is None:
        raise HTTPException(status_code=404, detail=f"Submission {submission_id} not found.")
    return {"submission": record}
