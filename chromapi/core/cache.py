"""
Redis-backed response cache for expensive read endpoints.

Design:
  - Keys are namespaced by DATA_VERSION so a release bump invalidates everything.
  - The cache is checked BEFORE the heavy/light concurrency guard is acquired, so a
    hit never consumes a query slot (that's the whole point on CPU-bound hardware).
  - Every Redis call is best-effort: on any error we log-and-continue, so a cache
    outage degrades to "always miss" and never turns an interactive request into a 500.

Usage:
    payload = await cached_json(
        make_key("compare_groups", {...params...}),
        ttl=CACHE_TTL_DEFAULT,
        compute=lambda: _compute_response(),   # async or sync callable returning JSON-able
    )
"""
from __future__ import annotations

import hashlib
import inspect
import json
import logging
from typing import Any, Awaitable, Callable

from prometheus_client import Counter

from config import CACHE_ENABLED, CACHE_TTL_DEFAULT, DATA_VERSION
from core.redis_client import get_cache_redis

logger = logging.getLogger(__name__)

cache_hits_total = Counter("hv_cache_hits_total", "Response-cache hits", ["endpoint"])
cache_misses_total = Counter("hv_cache_misses_total", "Response-cache misses", ["endpoint"])


def make_key(endpoint: str, params: dict[str, Any]) -> str:
    """Build a stable cache key from an endpoint name and its parameters.

    Params are canonicalised (sorted keys, compact separators) so semantically
    identical requests collide on the same key regardless of argument order.
    """
    canonical = json.dumps(params, sort_keys=True, separators=(",", ":"), default=str)
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return f"hv:cache:v{DATA_VERSION}-{_contacts_tag()}:{endpoint}:{digest}"


_TAG: str | None = None


def _contacts_tag() -> str:
    """The contact table's version + normalisation, e.g. 'c8ICE', so switching or re-pinning the table
    can never serve answers cached from another one (stale KR values under old field names after the
    ICE switch, or a v8 answer after a v9 re-pin). Resolved once; 'c?' if the table is unreadable
    (startup checks report that separately)."""
    global _TAG
    if _TAG is None:
        try:
            from services import contacts
            _TAG = f"c{contacts.table().version()}{contacts.normalization()}"
        except Exception:  # noqa: BLE001 — never break key building
            return "c?"
    return _TAG


async def _get(key: str) -> Any | None:
    try:
        raw = await get_cache_redis().get(key)
    except Exception as e:  # noqa: BLE001 — cache must never break the request path
        logger.warning("cache get failed (%s); serving uncached", e)
        return None
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        # Corrupt/legacy entry — treat as a miss.
        return None


async def _set(key: str, value: Any, ttl: int) -> None:
    try:
        payload = json.dumps(value, default=str).encode("utf-8")
        await get_cache_redis().set(key, payload, ex=ttl)
    except Exception as e:  # noqa: BLE001
        logger.warning("cache set failed (%s); continuing", e)


async def cached_json(
    key: str,
    compute: Callable[[], Awaitable[Any] | Any],
    ttl: int = CACHE_TTL_DEFAULT,
) -> Any:
    """Return a cached JSON-able value, or compute + store it on a miss.

    `compute` may be sync or async; its result is returned as-is on a miss and is
    only cached when it is not None (so a 404/empty computation isn't memoised).
    When CACHE_ENABLED is false, compute is always run and nothing is stored.
    """
    endpoint = key.split(":", 4)[3] if key.count(":") >= 4 else "unknown"

    if CACHE_ENABLED:
        hit = await _get(key)
        if hit is not None:
            cache_hits_total.labels(endpoint).inc()
            return hit
        cache_misses_total.labels(endpoint).inc()

    result = compute()
    if inspect.isawaitable(result):
        result = await result

    if CACHE_ENABLED and result is not None:
        await _set(key, result, ttl)

    return result
