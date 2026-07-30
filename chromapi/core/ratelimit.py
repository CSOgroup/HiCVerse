"""
Redis-backed fixed-window rate limiter — the shared "limiter primitive".

Unlike core.limits (a per-process threading.Semaphore for concurrency), this is
process-shared, so it survives multi-worker uvicorn and multiple replicas. It backs
per-API-key export quotas today and is the foundation for wider admission control.

Fixed-window counter: INCR a key bucketed by (now // window), set its TTL on first
touch. Simple and atomic enough; the only artefact is the usual window-boundary
burst, which is fine for coarse daily/'-per-minute' quotas. Fail-open: any Redis
error returns "allowed" so the limiter can never take the API down.
"""
from __future__ import annotations

import logging
import time

from prometheus_client import Counter

from core.redis_client import get_cache_redis

logger = logging.getLogger(__name__)

ratelimit_rejected_total = Counter(
    "hv_ratelimit_rejected_total", "Requests rejected by the rate limiter", ["scope"]
)


async def allow(key: str, limit: int, window: int, scope: str = "default") -> bool:
    """Return True if this hit is within `limit` per `window` seconds for `key`.

    On any Redis error we fail open (return True) rather than block traffic.
    """
    if limit <= 0:
        return True

    bucket = int(time.time()) // window
    redis_key = f"hv:rl:{scope}:{key}:{bucket}"
    try:
        client = get_cache_redis()
        count = await client.incr(redis_key)
        if count == 1:
            # First hit in this window — set the expiry (a little past the window so
            # the counter is readable right up to the boundary).
            await client.expire(redis_key, window + 1)
    except Exception as e:  # noqa: BLE001 — limiter must never break the request path
        logger.warning("rate limiter unavailable (%s); allowing request", e)
        return True

    if count > limit:
        ratelimit_rejected_total.labels(scope).inc()
        return False
    return True
