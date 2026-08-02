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
import datetime
import threading
from typing import Literal

from fastapi import APIRouter, Header, HTTPException, Query, Request
from starlette.concurrency import run_in_threadpool

from config import COMPLETION_DAILY_LIMIT, CURATOR_API_KEY
from core.limits import light_semaphore, run_guarded
from models.submission import CompleteRequest, SubmissionCreate
from services import completion, submissions

router = APIRouter(tags=["submissions"])

# --- crude in-memory daily rate limit (single-process, resets at UTC midnight) -----
_rl_lock = threading.Lock()
_rl_day: datetime.date | None = None
_rl_counts: dict[str, int] = {}
_PER_IP_DAILY = 20


def _check_rate_limit(ip: str) -> None:
    global _rl_day, _rl_counts
    today = datetime.datetime.now(datetime.timezone.utc).date()
    with _rl_lock:
        if _rl_day != today:
            _rl_day = today
            _rl_counts = {}
        total = sum(_rl_counts.values())
        if total >= COMPLETION_DAILY_LIMIT:
            raise HTTPException(status_code=503, detail="Daily AI-completion limit reached. Try again tomorrow.")
        if _rl_counts.get(ip, 0) >= _PER_IP_DAILY:
            raise HTTPException(status_code=429, detail="Per-user AI-completion limit reached. Try again tomorrow.")
        _rl_counts[ip] = _rl_counts.get(ip, 0) + 1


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

    ip = request.client.host if request.client else "unknown"
    _check_rate_limit(ip)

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
async def create(payload: SubmissionCreate):
    if not payload.submitter_email.strip():
        raise HTTPException(status_code=422, detail="A submitter email is required.")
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
