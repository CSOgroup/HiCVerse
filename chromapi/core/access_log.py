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

    chromapi sits behind Traefik, so `request.client.host` is always the proxy.
    The original client is the leftmost `X-Forwarded-For` entry.
    """
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        first = forwarded.split(",")[0].strip()
        if first:
            return first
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
