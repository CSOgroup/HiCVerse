"""Structured access logging.

One JSON line per request: method, path, status, duration, client IP. Traefik's
edge rate limits are set by guesswork until there is a record of who calls what
and how often; this is that record.

Deliberately narrow about what it records:
  - path only, never the query string — filter values are long and uninteresting
  - never headers — API keys travel in `X-API-Key`
"""
from __future__ import annotations

import json
import logging
import time

from fastapi import Request

logger = logging.getLogger("chromapi.access")

# Prometheus scrapes /metrics every few seconds and the health check is polled by
# compose; both would drown out real traffic.
EXCLUDED_PATHS = frozenset({"/metrics", "/api/v1"})


def configure_access_log(level: int = logging.INFO) -> None:
    """Give the access logger its own stdout handler.

    Uvicorn configures its own loggers but not ours, so without this the lines are
    swallowed or reformatted depending on how the app was started. The formatter is
    bare `%(message)s` so each line is parseable JSON, and propagation is off so a
    configured root logger cannot duplicate every line.
    """
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(message)s"))
        logger.addHandler(handler)
    logger.setLevel(level)
    logger.propagate = False


def client_ip(request: Request) -> str:
    """The real client IP rather than the proxy's.

    chromapi sits behind Traefik, so `request.client.host` is always the proxy and is
    useless for identifying a caller — that is why anything per-client must come from
    `X-Forwarded-For`.

    Takes the **rightmost** entry, not the leftmost. XFF is a list appended to by each
    hop, so the leftmost entry is whatever the *client* sent — fully attacker-controlled.
    Using it meant the access log could be forged, and would have made any rate limit
    keyed on it bypassable by rotating a header value.

    The rightmost entry is the one written by the hop closest to us, i.e. Traefik, and
    it is the actual TCP peer Traefik saw. This is correct whether Traefik appends to a
    client-supplied XFF or replaces it outright, which is why it is preferred over
    depending on that behaviour:

        client sends:  X-Forwarded-For: 1.2.3.4          (a lie)
        Traefik appends:                 1.2.3.4, 9.8.7.6
                                                  ^^^^^^^ the real peer

    This assumes exactly ONE proxy hop in front of chromapi. If a second reverse proxy
    or a CDN is ever put in front of Traefik, the rightmost entry becomes that proxy and
    this needs to skip a known number of trailing hops instead.
    """
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        parts = [p.strip() for p in forwarded.split(",") if p.strip()]
        if parts:
            return parts[-1]
    return request.client.host if request.client else "-"


async def access_log_middleware(request: Request, call_next):
    if request.url.path in EXCLUDED_PATHS:
        return await call_next(request)

    start = time.perf_counter()
    status = 500  # stands if call_next raises; the handler turns it into a 500
    try:
        response = await call_next(request)
        status = response.status_code
        return response
    finally:
        logger.info(json.dumps({
            "event": "request",
            "method": request.method,
            "path": request.url.path,
            "status": status,
            "duration_ms": round((time.perf_counter() - start) * 1000, 1),
            "client_ip": client_ip(request),
        }))
