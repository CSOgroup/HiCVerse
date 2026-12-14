"""Notice when one client walks the data endpoints across a whole chromosome.

The contact and compartment endpoints answer a window at a time, which is how the web app
and notebooks use them. A client that tiles a chromosome window after window is doing
something else: rebuilding per-sample data that the download embargo holds back. This
module does not block anything. It records which 1 Mb windows each client has touched and,
when one client has covered a large share of a chromosome (or of the genome), it says so:
a gauge that Grafana alerts on, and an access-log line with the client's details.

Per client and chromosome, a Redis bitmap holds one bit per 1 Mb window. The keys slide:
every touch renews a WINDOW_S expiry, so a session counts as long as it never pauses for
longer than that, which also catches a slow, polite crawl. A small per-client counter holds
the genome-wide total of distinct windows.

Fail-open like core.ratelimit: any Redis error is logged at debug level and ignored, and
nothing here runs before the response is produced.

The gauge carries the client (API key owner, else IP) as a label so the alert can name it.
Cardinality is bounded because only flagged clients get a series, and a series is
dropped KEEP_S after it was set, by expire_loop() on a timer, not only when the next
watched request happens to arrive. One flag therefore means one e-mail: the series
disappears well before Grafana's repeat interval, and resolved messages are off.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time

from fastapi import Request
from prometheus_client import Counter, Gauge

from config import (SCAN_WATCH_CHROM_FRACTION, SCAN_WATCH_ENABLED, SCAN_WATCH_GENOME_MB,
                    SCAN_WATCH_KEEP_S, SCAN_WATCH_WINDOW_S)
from core.access_log import client_ip, logger as access_logger
from core.redis_client import get_cache_redis

log = logging.getLogger(__name__)

WINDOW_BP = 1_000_000

# Endpoints that return map data over a window, by kind. Annotation endpoints (gene lists,
# cytobands, promoter bins) are public reference data and are not watched.
WATCHED = {
    "/api/v1/regions/regionSlice": "contacts",
    "/api/v1/regions/compare_groups": "contacts",
    "/api/v1/compartments/region": "compartments",
    "/api/v1/compartments/rank_profile": "compartments",
    "/api/v1/compartments/compare_rank": "compartments",
}

# hg38 primary assembly lengths (bp).
CHROM_SIZES = {
    "chr1": 248_956_422, "chr2": 242_193_529, "chr3": 198_295_559, "chr4": 190_214_555,
    "chr5": 181_538_259, "chr6": 170_805_979, "chr7": 159_345_973, "chr8": 145_138_636,
    "chr9": 138_394_717, "chr10": 133_797_422, "chr11": 135_086_622, "chr12": 133_275_309,
    "chr13": 114_364_328, "chr14": 107_043_718, "chr15": 101_991_189, "chr16": 90_338_345,
    "chr17": 83_257_441, "chr18": 80_373_285, "chr19": 58_617_616, "chr20": 64_444_167,
    "chr21": 46_709_983, "chr22": 50_818_468, "chrX": 156_040_895, "chrY": 57_227_415,
}

scan_flagged_total = Counter(
    "hv_scan_flagged_total", "Clients flagged for covering much of a chromosome or the genome",
    ["scope", "kind"])
scan_coverage = Gauge(
    "hv_scan_coverage", "Share of a chromosome (scope=chromosome) or Mb of the genome "
    "(scope=genome) one flagged client has covered in its current session",
    ["client", "scope", "target", "kind"])
_gauge_set_at: dict[tuple[str, str, str, str], float] = {}


def windows(chrom: str, start: int | None, end: int | None) -> range:
    """1 Mb window indices a request covers; the whole chromosome when no bounds are given."""
    size = CHROM_SIZES[chrom]
    lo = 0 if start is None else max(0, start)
    hi = size if end is None else min(size, end)
    if hi <= lo:
        return range(0)
    return range(lo // WINDOW_BP, (hi - 1) // WINDOW_BP + 1)


def n_windows(chrom: str) -> int:
    return (CHROM_SIZES[chrom] - 1) // WINDOW_BP + 1


def client_key(request: Request) -> str:
    """An API key's owner when one was resolved, else the client IP."""
    owner = getattr(request.state, "api_owner", None)
    if owner and owner not in ("web-ui", "anonymous"):
        return f"key:{owner}"
    return client_ip(request)


def _int(v: str | None) -> int | None:
    try:
        return int(v) if v not in (None, "") else None
    except ValueError:
        return None


def _expire_old_series(now: float) -> None:
    for labels, t in list(_gauge_set_at.items()):
        if now - t > SCAN_WATCH_KEEP_S:
            try:
                scan_coverage.remove(*labels)
            except KeyError:
                pass
            _gauge_set_at.pop(labels, None)


async def expire_loop(every_s: int = 300) -> None:
    """Drop flagged series older than KEEP_S on a timer (started from the app's lifespan)."""
    while True:
        await asyncio.sleep(every_s)
        try:
            _expire_old_series(time.time())
        except Exception as e:  # noqa: BLE001 — never let the loop die
            log.debug("scan watch expiry skipped: %s", e)


async def record(client: str, kind: str, chrom: str, idx: range, redis=None) -> list[dict]:
    """Mark the windows, and return the flags this request newly raised (usually none)."""
    if not idx:
        return []
    r = redis or get_cache_redis()
    k_chrom = f"hv:scan:{client}:{kind}:{chrom}"
    k_genome = f"hv:scan:{client}:{kind}:genome"
    pipe = r.pipeline()
    for i in idx:
        pipe.setbit(k_chrom, i, 1)
    pipe.expire(k_chrom, SCAN_WATCH_WINDOW_S)
    old_bits = (await pipe.execute())[: len(idx)]
    new = sum(1 for b in old_bits if not b)

    pipe = r.pipeline()
    pipe.bitcount(k_chrom)
    pipe.incrby(k_genome, new)
    pipe.expire(k_genome, SCAN_WATCH_WINDOW_S)
    covered, genome_mb, _ = await pipe.execute()

    flags = []
    frac = covered / n_windows(chrom)
    if frac >= SCAN_WATCH_CHROM_FRACTION:
        # once per client, kind and chromosome per session
        if await r.set(f"hv:scan:flag:{client}:{kind}:{chrom}", 1, nx=True, ex=SCAN_WATCH_WINDOW_S):
            flags.append(dict(scope="chromosome", target=chrom, value=round(frac, 3)))
    if genome_mb >= SCAN_WATCH_GENOME_MB:
        if await r.set(f"hv:scan:flag:{client}:{kind}:genome", 1, nx=True, ex=SCAN_WATCH_WINDOW_S):
            flags.append(dict(scope="genome", target="genome", value=int(genome_mb)))
    return flags


async def scan_watch_middleware(request: Request, call_next):
    response = await call_next(request)
    kind = WATCHED.get(request.url.path)
    if not SCAN_WATCH_ENABLED or kind is None or request.method != "GET" or response.status_code >= 400:
        return response
    q = request.query_params
    chrom = q.get("chrom")
    if chrom not in CHROM_SIZES:
        return response
    try:
        client = client_key(request)
        flags = await record(client, kind, chrom, windows(chrom, _int(q.get("start")), _int(q.get("end"))))
        now = time.time()
        _expire_old_series(now)
        for f in flags:
            scan_flagged_total.labels(f["scope"], kind).inc()
            labels = (client, f["scope"], f["target"], kind)
            scan_coverage.labels(*labels).set(f["value"])
            _gauge_set_at[labels] = now
            access_logger.warning(json.dumps({
                "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "event": "scan_flagged", "client": client, "client_ip": client_ip(request),
                "user_agent": (request.headers.get("user-agent") or "-")[:200],
                "api_owner": getattr(request.state, "api_owner", None),
                "kind": kind, **f,
            }))
    except Exception as e:  # noqa: BLE001 — watching must never break the request path
        log.debug("scan watch skipped: %s", e)
    return response
