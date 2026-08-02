"""
Shared async Redis client for the response cache and the rate limiter.

This is a SEPARATE instance from the Celery broker (see config.CACHE_REDIS_URL):
the broker is noeviction, this one is allkeys-lru. Timeouts are deliberately short
so a slow or dead cache degrades to a miss rather than adding latency to a request.
Callers must treat every operation as best-effort and fail open on error.
"""
from __future__ import annotations

import redis.asyncio as aioredis

from config import CACHE_REDIS_URL

# Short timeouts: a request must never block waiting on the cache. If the cache is
# slow/down we take the miss and hit the real query path instead.
_SOCKET_TIMEOUT = 0.5  # seconds

_client: aioredis.Redis | None = None


def get_cache_redis() -> aioredis.Redis:
    """Return a lazily-created, process-wide async Redis client for the cache instance.

    decode_responses=False: values are stored as raw bytes (JSON/UTF-8), which keeps
    binary payloads and byte-length accounting straightforward.
    """
    global _client
    if _client is None:
        _client = aioredis.from_url(
            CACHE_REDIS_URL,
            decode_responses=False,
            socket_timeout=_SOCKET_TIMEOUT,
            socket_connect_timeout=_SOCKET_TIMEOUT,
            retry_on_timeout=False,
            health_check_interval=30,
        )
    return _client
