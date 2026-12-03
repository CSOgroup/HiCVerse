"""
Interactive query jobs: heavy queries the browser runs through the "interactive" Celery queue.

Flow: the endpoint (called with job=1) answers a cached result directly, otherwise submits
tasks.query_job_task and returns 202 {job_id}. The task runs services.heavy_queries.JOBS[name]
and writes the result into the response cache under the same key the endpoint uses, so the
result URL, and any later identical request, are served from the cache. The task's own
result is only a small status record ({ok, cache_key} or {ok: false, status_code, detail}).

The queue has its own worker (compose: celery-interactive, prefork pool), so these never wait
behind a 30-minute chromosome export, and DELETE /jobs/{id} can terminate a running query.
"""
from __future__ import annotations

import os

from config import CACHE_ENABLED

QUEUE = "interactive"
# A job is an interactive query: if it has not finished in this time it is not going to be
# looked at. Both limits are per task, independent of the export queue's 30 min.
SOFT_LIMIT_S = int(os.environ.get("QUERY_JOB_SOFT_LIMIT_S") or 240)
HARD_LIMIT_S = int(os.environ.get("QUERY_JOB_HARD_LIMIT_S") or 270)
# How long a job's result stays in the response cache (it must outlive the browser's poll).
RESULT_TTL_S = int(os.environ.get("QUERY_JOB_RESULT_TTL_S") or 3600)


def jobs_available() -> bool:
    """Jobs hand their result over through the response cache; without it, answer directly."""
    return CACHE_ENABLED


def submit(name: str, params: dict, cache_key: str) -> str:
    from worker import celery_app
    res = celery_app.send_task("tasks.query_job_task", args=[name, params, cache_key], queue=QUEUE,
                               soft_time_limit=SOFT_LIMIT_S, time_limit=HARD_LIMIT_S)
    return res.id


def queued_response(job_id: str) -> dict:
    base = f"/api/v1/jobs/{job_id}"
    return {"job_id": job_id, "status": "queued", "status_url": base, "result_url": f"{base}/result"}
