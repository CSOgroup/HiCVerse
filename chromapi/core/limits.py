# app/core/limits.py
import threading
from typing import Any, Callable

from fastapi import HTTPException
from starlette.concurrency import run_in_threadpool

# Concurrency guards for synchronous (client-blocking) queries. Celery/Redis
# handle deferred jobs; these bound interactive requests, where shedding with a
# 503 is better than an unbounded wait.
#
# Measured on the dev VM (12 CPU / 128 GB) — see scripts/loadtest/:
#   compare_groups, 426 samples x 10 Mb @ 50kbp
#     concurrency: 1     2     4      8      16
#     rps:         0.17  0.28  0.26   0.32   0.36     <- flat past 2
#     p95 (s):     6.3   7.8   16.5   29.0   56.7     <- ~7x degradation
#     peak (MB):   2770  4233  7033   10148  19702    <- ~1.2 GB per in-flight query
# Throughput stops improving beyond 2 concurrent, so extra load only adds latency
# and memory. Consistent with POLARS_MAX_THREADS=4 on 12 cores (2 x 4 = 8 threads,
# leaving headroom for CELERY_CONCURRENCY=2).
#
# NOTE: threading.Semaphore is per-process. Valid while uvicorn runs single-process
# (see chromapi/Dockerfile). If --workers or replicas are added, replace with a
# Redis-backed (and ideally per-client) limiter.
HEAVY_QUERY_LIMIT = 2
LIGHT_QUERY_LIMIT = 20

heavy_semaphore = threading.Semaphore(HEAVY_QUERY_LIMIT)
light_semaphore = threading.Semaphore(LIGHT_QUERY_LIMIT)


async def run_guarded(semaphore, func: Callable[..., Any], *args, **kwargs):
    """Run a blocking query in the threadpool behind a concurrency guard.

    Sheds excess load with 503 instead of queueing it: past the limit, extra
    in-flight queries add latency and memory without adding throughput.

    Endpoint tiering is based on measured cost (scripts/loadtest/):
      heavy — compare_groups (~6-9s), promoter_heatmap (~4.4s / 19.9 MB @ n=426),
              raw promoter contacts, whole-chromosome subcompartment matrices
      light — promoter/L1 profiles (~2s, tiny payloads), rank profiles (~0.9s),
              subcompartment region queries
    """
    if not semaphore.acquire(blocking=False):
        raise HTTPException(
            status_code=503,
            detail="Too many concurrent queries. Try again later.",
        )

    try:
        return await run_in_threadpool(func, *args, **kwargs)
    finally:
        semaphore.release()
