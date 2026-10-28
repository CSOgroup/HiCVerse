# app/core/limits.py
import asyncio
import os
import threading
import time
from typing import Any, Callable

from fastapi import HTTPException
from starlette.concurrency import run_in_threadpool

# Concurrency guards for synchronous (client-blocking) queries. Celery/Redis
# handle deferred jobs; these bound interactive requests.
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
# Past the limit a request now waits briefly for a slot (a bounded queue) instead of
# failing at once: under a short burst a user sees a few seconds of delay rather than an
# error. It still gets a 503 (with Retry-After) when the wait times out or too many
# requests are already waiting, so memory and latency stay bounded.
#
# NOTE: threading.Semaphore is per-process. Valid while uvicorn runs single-process
# (see chromapi/Dockerfile). If --workers or replicas are added, replace with a
# Redis-backed (and ideally per-client) limiter.
HEAVY_QUERY_LIMIT = 2
LIGHT_QUERY_LIMIT = 20

heavy_semaphore = threading.Semaphore(HEAVY_QUERY_LIMIT)
light_semaphore = threading.Semaphore(LIGHT_QUERY_LIMIT)

# How long a request may wait for a slot, and how many may wait at once, per tier.
_QUEUE = {
    id(heavy_semaphore): (float(os.environ.get("HEAVY_QUEUE_WAIT_S") or 15),
                          int(os.environ.get("HEAVY_QUEUE_MAX") or 8)),
    id(light_semaphore): (float(os.environ.get("LIGHT_QUEUE_WAIT_S") or 5),
                          int(os.environ.get("LIGHT_QUEUE_MAX") or 40)),
}
_waiting: dict[int, int] = {}
_POLL_S = 0.05

# Region queries are tiered by cost, not by endpoint: a few samples over a small window
# are as cheap as a "light" query, so they should not hold one of the two heavy slots.
# Cost ~ samples x bins^2 / 2 contacts in the upper triangle of the window. For scale:
# 100 samples x 2 Mb @ 10 kb (200 bins) = 2.0 M cells took ~10 s uncached in the load test.
LIGHT_REGION_MAX_CELLS = int(os.environ.get("LIGHT_REGION_MAX_CELLS") or 500_000)
_BIN_BP = {"10kbp": 10_000, "50kbp": 50_000, "100kbp": 100_000}


def region_guard(n_samples: int, start: int, end: int, resolution: str):
    """Semaphore for a region query: light if its contact count is small, else heavy."""
    n_bins = max(1, (int(end) - int(start)) // _BIN_BP.get(resolution, 10_000))
    cells = n_samples * n_bins * (n_bins + 1) // 2
    return light_semaphore if cells <= LIGHT_REGION_MAX_CELLS else heavy_semaphore


async def _acquire(semaphore) -> None:
    if semaphore.acquire(blocking=False):
        return
    wait_s, max_waiting = _QUEUE.get(id(semaphore), (0.0, 0))
    key = id(semaphore)
    if _waiting.get(key, 0) >= max_waiting or wait_s <= 0:
        raise HTTPException(503, "Too many concurrent queries. Try again shortly.",
                            headers={"Retry-After": "10"})
    _waiting[key] = _waiting.get(key, 0) + 1
    try:
        deadline = time.monotonic() + wait_s
        # Poll from the event loop: blocking on the threading semaphore here would stall
        # every other request, and parking a worker thread per waiter would starve the pool.
        while time.monotonic() < deadline:
            await asyncio.sleep(_POLL_S)
            if semaphore.acquire(blocking=False):
                return
    finally:
        _waiting[key] -= 1
    raise HTTPException(503, "Server busy: no query slot freed in time. Try again shortly.",
                        headers={"Retry-After": "10"})


async def run_guarded(semaphore, func: Callable[..., Any], *args, **kwargs):
    """Run a blocking query in the threadpool behind a concurrency guard.

    Waits up to the tier's queue time for a free slot; sheds with 503 + Retry-After when
    the wait expires or the queue is full (past the limit, extra in-flight queries add
    latency and memory without adding throughput).

    Endpoint tiering is based on measured cost (scripts/loadtest/):
      heavy — compare_groups (~6-9s), promoter_heatmap (~4.4s / 19.9 MB @ n=426),
              raw promoter contacts, whole-chromosome subcompartment matrices;
              region queries above LIGHT_REGION_MAX_CELLS (see region_guard)
      light — promoter/L1 profiles (~2s, tiny payloads), rank profiles (~0.9s),
              subcompartment region queries, small region queries
    """
    await _acquire(semaphore)
    try:
        return await run_in_threadpool(func, *args, **kwargs)
    finally:
        semaphore.release()
