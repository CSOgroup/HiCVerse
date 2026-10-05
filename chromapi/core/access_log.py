"""Structured access logging.

One JSON line per request: method, path, status, duration, client IP. Traefik's
edge rate limits are set by guesswork until there is a record of who calls what
and how often; this is that record.

Written to stdout *and* to a rotating file under ACCESS_LOG_DIR, because stdout is not
a record: Docker's json-file driver stores it inside the container, so every rebuild
discards the previous container's lines. DATA_ROOT is a bind mount, so the file survives.

Deliberately narrow about what it records:
  - path only, never the query string — filter values are long and uninteresting
  - never headers, except a truncated User-Agent — API keys travel in `X-API-Key`

User-Agent is kept because it is the only cheap signal that separates a browser from a
script (`python-requests`, `curl`, `R`), which is the question both usage reporting and
any "who bulk-downloaded this" investigation actually turn on. api_owner is recorded when
a gated endpoint resolved one, so a keyed caller's activity is attributable to them
rather than to an IP that may be shared or rotated.
"""
from __future__ import annotations

import json
import logging
import logging.handlers
import time

from fastapi import Request

from config import ACCESS_LOG_DIR, ACCESS_LOG_KEEP_DAYS

logger = logging.getLogger("chromapi.access")

# Marks the handlers this module owns. The guard below used to be `if not
# logger.handlers`, which skipped configuration whenever *anything* had already attached
# a handler to this logger — pytest's capture plugin does, and so could a uvicorn or
# root-logger setup, in which case the access log would silently never be written at all.
# Checking for our own handlers makes the call idempotent without being derailed by a
# foreign one.
_OWNED = "_chromapi_access_handler"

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
    if not any(getattr(h, _OWNED, False) for h in logger.handlers):
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(message)s"))
        setattr(handler, _OWNED, True)
        logger.addHandler(handler)

        # Second handler, to a file that outlives the container. Failure to open it must
        # never take the API down — a read-only or missing DATA_ROOT degrades to
        # stdout-only with a warning, which is what the old behaviour already was.
        try:
            ACCESS_LOG_DIR.mkdir(parents=True, exist_ok=True)
            file_handler = logging.handlers.TimedRotatingFileHandler(
                ACCESS_LOG_DIR / "access.jsonl",
                when="midnight",
                utc=True,
                backupCount=ACCESS_LOG_KEEP_DAYS,
                # Opened eagerly, not delay=True: with the open deferred to the first
                # request, an unwritable *file* escapes the except below and surfaces as
                # a stderr traceback on every request instead of one clear warning here.
            )
            file_handler.setFormatter(logging.Formatter("%(message)s"))
            setattr(file_handler, _OWNED, True)
            logger.addHandler(file_handler)
        except OSError as exc:
            logging.getLogger(__name__).warning(
                "access log file disabled (%s): %s — stdout only, so the record does "
                "not survive a container rebuild", ACCESS_LOG_DIR, exc,
            )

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
        record = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "event": "request",
            "method": request.method,
            "path": request.url.path,
            "status": status,
            "duration_ms": round((time.perf_counter() - start) * 1000, 1),
            "client_ip": client_ip(request),
            # Truncated: a User-Agent is attacker-controlled and unbounded, and a long
            # one would be the whole line.
            "user_agent": (request.headers.get("user-agent") or "-")[:200],
        }
        # Set by core.security._require_api_key on gated routes. The middleware's finally
        # runs after the route, so the value is present by now. "web-ui" means the
        # same-origin exemption matched; "anonymous" means the key registry is empty.
        owner = getattr(request.state, "api_owner", None)
        if owner:
            record["api_owner"] = owner
        logger.info(json.dumps(record))
