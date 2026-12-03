"""Status, result and cancellation of interactive query jobs (core/jobs.py)."""
from __future__ import annotations

import json

from celery.result import AsyncResult
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response

from core.cache import _get
from core.security import require_read_key
from worker import celery_app

router = APIRouter(tags=["jobs"])

_STATUS = {"PENDING": "queued", "RECEIVED": "queued", "STARTED": "running", "RETRY": "running",
           "SUCCESS": "done", "FAILURE": "failed", "REVOKED": "cancelled"}


def _job(job_id: str) -> tuple[str, dict]:
    task = AsyncResult(job_id, app=celery_app)
    status = _STATUS.get(task.status, task.status.lower())
    info: dict = {}
    if status == "done":
        r = task.result if isinstance(task.result, dict) else {}
        if not r.get("ok"):
            status = "failed"
            info = {"status_code": r.get("status_code", 500), "detail": r.get("detail", "Query failed")}
        else:
            info = {"cache_key": r.get("cache_key")}
    elif status == "failed":
        # A Celery failure (time limit, worker crash) rather than a request error.
        info = {"status_code": 500, "detail": "The query did not finish (time limit or worker error)."}
    return status, info


@router.get("/{job_id}", summary="Status of an interactive query job",
            description="queued | running | done | failed | cancelled. When done, fetch `/result`.")
def job_status(job_id: str):
    status, info = _job(job_id)
    out = {"job_id": job_id, "status": status}
    if status == "failed":
        out.update(status_code=info["status_code"], detail=info["detail"])
    return out


@router.get("/{job_id}/result", summary="Result of a finished interactive query job",
            dependencies=[Depends(require_read_key)])
async def job_result(job_id: str):
    status, info = _job(job_id)
    if status == "failed":
        raise HTTPException(info["status_code"], info["detail"])
    if status != "done":
        raise HTTPException(409, f"Job is {status}")
    hit = await _get(info["cache_key"])
    if hit is None:
        raise HTTPException(410, "The result has expired; run the query again.")
    return Response(json.dumps(hit, default=str), media_type="application/json")


@router.delete("/{job_id}", summary="Cancel an interactive query job",
               description="Dequeues a waiting job, or terminates it if it is running.")
def job_cancel(job_id: str):
    celery_app.control.revoke(job_id, terminate=True, signal="SIGTERM")
    return {"job_id": job_id, "status": "cancelled"}
