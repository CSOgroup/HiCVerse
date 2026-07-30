"""
API-key gating for the expensive export endpoints.

Generalises the single-secret CURATOR_API_KEY pattern (routers/submissions.py) into
a small key->owner registry parsed from EXPORT_API_KEYS ("key1:alice,key2:bob").
Each accepted key gets a per-key daily submission quota enforced via the Redis rate
limiter.

Rollout is fail-open by design: with no keys configured the registry is empty and the
dependency allows every request (logging a one-time warning), so the gate can be
deployed before keys are provisioned and switched on simply by setting the env var.
"""
from __future__ import annotations

import logging

from fastapi import Header, HTTPException

from config import EXPORT_API_KEYS, EXPORT_DAILY_QUOTA
from core.ratelimit import allow

logger = logging.getLogger(__name__)

_DAY_SECONDS = 86_400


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


_REGISTRY = _parse_registry(EXPORT_API_KEYS)
_warned_open = False


async def require_export_key(x_api_key: str | None = Header(None)) -> str:
    """FastAPI dependency guarding export submissions.

    - No keys configured -> allow (fail-open rollout), warn once. Returns "anonymous".
    - Key missing/unknown -> 401.
    - Valid key over its daily quota -> 429.
    - Valid key within quota -> returns the owner label.
    """
    global _warned_open
    if not _REGISTRY:
        if not _warned_open:
            logger.warning(
                "EXPORT_API_KEYS is empty — export endpoints are UNGATED. "
                "Set EXPORT_API_KEYS to enforce per-key quotas."
            )
            _warned_open = True
        return "anonymous"

    if not x_api_key or x_api_key not in _REGISTRY:
        raise HTTPException(status_code=401, detail="Invalid or missing API key.")

    owner = _REGISTRY[x_api_key]
    if not await allow(owner, EXPORT_DAILY_QUOTA, _DAY_SECONDS, scope="export"):
        raise HTTPException(
            status_code=429,
            detail=f"Daily export quota ({EXPORT_DAILY_QUOTA}) reached. Try again tomorrow.",
        )
    return owner
