"""
API-key gating for expensive endpoints, with a same-origin exemption for the web UI.

Generalises the single-secret CURATOR_API_KEY pattern (routers/submissions.py) into
a small key->owner registry parsed from EXPORT_API_KEYS ("key1:alice,key2:bob").

Design (guard *programmatic* access, not the UI):
  1. EXPORT_API_KEYS empty        -> allow every request (fail-open rollout), warn once.
  2. Same-origin browser request  -> allow with no key. The box is already bounded by
     the concurrency semaphore + Celery limits + quotas regardless of caller, so the
     key is for attribution/fairness on *external* callers, not raw protection — and
     this keeps the frontend key-free. Same-origin = the Origin/Referer host equals the
     request's own Host (Traefik preserves Host), or is listed in TRUSTED_ORIGINS.
     Spoofable, but that's acceptable given the threat model.
  3. External caller              -> require X-API-Key (401), then a per-key quota via
     the Redis rate limiter (429).
"""
from __future__ import annotations

import logging
from urllib.parse import urlsplit

from fastapi import Header, HTTPException, Request

from config import (
    API_READ_RATE_LIMIT,
    EXPORT_API_KEYS,
    EXPORT_DAILY_QUOTA,
    TRUSTED_ORIGINS,
)
from core.ratelimit import allow

logger = logging.getLogger(__name__)

_DAY_SECONDS = 86_400
_MINUTE_SECONDS = 60


def _parse_registry(raw: str) -> dict[str, str]:
    """Parse "key1:owner1,key2:owner2" into {key: owner}, ignoring blanks."""
    registry: dict[str, str] = {}
    for entry in raw.split(","):
        entry = entry.strip()
        if not entry:
            continue
        key, _, owner = entry.partition(":")
        key = key.strip()
        if key:
            registry[key] = owner.strip() or key
    return registry


def _parse_origins(raw: str) -> set[str]:
    """Parse a comma-separated host[:port] allowlist into a lowercased set."""
    return {h.strip().lower() for h in raw.split(",") if h.strip()}


_REGISTRY = _parse_registry(EXPORT_API_KEYS)
_TRUSTED = _parse_origins(TRUSTED_ORIGINS)
_warned_open = False


def _is_same_origin(request: Request) -> bool:
    """True if the request looks like it came from the app's own web UI.

    Compares the host in the Origin header (or Referer, as a fallback for GETs where
    browsers omit Origin) against the request's own Host header, plus TRUSTED_ORIGINS.
    """
    host = (request.headers.get("host") or "").lower()
    for header in ("origin", "referer"):
        value = request.headers.get(header)
        if not value:
            continue
        netloc = urlsplit(value).netloc.lower()
        if not netloc:
            continue
        if (host and netloc == host) or netloc in _TRUSTED:
            return True
    return False


async def _require_api_key(
    request: Request,
    x_api_key: str | None,
    *,
    scope: str,
    quota: int,
    window: int,
    over_quota_detail: str,
) -> str:
    """Shared gate. Returns an owner/label on success, raises 401/429 otherwise."""
    global _warned_open
    if not _REGISTRY:
        if not _warned_open:
            logger.warning(
                "EXPORT_API_KEYS is empty — gated endpoints are UNGATED. "
                "Set EXPORT_API_KEYS to enforce per-key quotas on external callers."
            )
            _warned_open = True
        request.state.api_owner = "anonymous"
        return "anonymous"

    # The web UI is trusted (same-origin) and never needs a key.
    if _is_same_origin(request):
        request.state.api_owner = "web-ui"
        return "web-ui"

    if not x_api_key or x_api_key not in _REGISTRY:
        raise HTTPException(status_code=401, detail="Invalid or missing API key.")

    owner = _REGISTRY[x_api_key]
    request.state.api_owner = owner
    if not await allow(owner, quota, window, scope=scope):
        raise HTTPException(status_code=429, detail=over_quota_detail)
    return owner


async def require_export_key(
    request: Request, x_api_key: str | None = Header(None)
) -> str:
    """Gate for export submissions — daily per-key quota, UI exempt."""
    return await _require_api_key(
        request,
        x_api_key,
        scope="export",
        quota=EXPORT_DAILY_QUOTA,
        window=_DAY_SECONDS,
        over_quota_detail=f"Daily export quota ({EXPORT_DAILY_QUOTA}) reached. Try again tomorrow.",
    )


async def require_read_key(
    request: Request, x_api_key: str | None = Header(None)
) -> str:
    """Gate for heavy read endpoints — per-minute per-key rate limit, UI exempt."""
    return await _require_api_key(
        request,
        x_api_key,
        scope="read",
        quota=API_READ_RATE_LIMIT,
        window=_MINUTE_SECONDS,
        over_quota_detail=f"Rate limit ({API_READ_RATE_LIMIT}/min) reached. Slow down or request a higher quota.",
    )
