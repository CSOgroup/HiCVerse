#!/usr/bin/env python3
"""
chromAPI load-test harness.

Produces a baseline latency table (p50/p95/p99) across cohort size and region
size, a concurrency sweep that empirically tests HEAVY_QUERY_LIMIT, and peak
container memory per scenario.

Target the DEV instance (default http://localhost:8080), not production.

  Run ON the dev host where possible. Through an SSH tunnel the added RTT and
  throughput throttling mean concurrency/throughput numbers describe the tunnel,
  not the API — use them only for relative comparison in that case. The
  `control_metadata` scenario quantifies that overhead.

Usage:
    python3 bench.py --smoke                 # quick sanity run
    python3 bench.py                         # default sweeps
    python3 bench.py --full --repeats 10     # cross product
    python3 bench.py --only compare          # scenario name substring filter
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

try:
    import aiohttp
except ImportError:
    sys.exit("aiohttp is required:  pip install aiohttp")

import scenarios as S
from monitor import ResourceMonitor

RESULTS = Path(__file__).parent / "results"


# --- stats ------------------------------------------------------------------

def pct(values: list[float], p: float) -> float:
    """Linear-interpolated percentile (p in 0..1)."""
    if not values:
        return float("nan")
    xs = sorted(values)
    if len(xs) == 1:
        return xs[0]
    k = (len(xs) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


# --- HTTP -------------------------------------------------------------------

async def fetch_metadata(session: aiohttp.ClientSession, base: str) -> list[dict]:
    async with session.get(f"{base}/api/v1/metadata") as r:
        r.raise_for_status()
        return await r.json()


async def one_request(session: aiohttp.ClientSession, base: str, scen: dict,
                      timeout: float) -> dict:
    url = f"{base}{scen['path']}"
    t0 = time.perf_counter()
    status, nbytes, err = 0, 0, ""
    try:
        kw = {"timeout": aiohttp.ClientTimeout(total=timeout)}
        if scen["method"] == "POST":
            ctx = session.post(url, json=scen.get("json"), **kw)
        else:
            ctx = session.get(url, params=scen.get("params") or None, **kw)
        async with ctx as resp:
            status = resp.status
            nbytes = len(await resp.read())
    except asyncio.TimeoutError:
        err = "timeout"
    except Exception as e:  # noqa: BLE001 - record and continue
        err = type(e).__name__
    return {"elapsed": time.perf_counter() - t0, "status": status,
            "bytes": nbytes, "error": err}


async def run_scenario(session: aiohttp.ClientSession, base: str, scen: dict,
                       repeats: int, concurrency: int, timeout: float,
                       container: str) -> tuple[list[dict], dict]:
    """Warmup (excluded) -> cold sample -> warm repeats. Returns (rows, summary)."""
    # Cold: first touch, before any warmup. Real user experience on a fresh shard.
    cold = await one_request(session, base, scen, timeout)

    sem = asyncio.Semaphore(concurrency)

    async def guarded():
        async with sem:
            return await one_request(session, base, scen, timeout)

    with ResourceMonitor(container) as mon:
        t0 = time.perf_counter()
        results = await asyncio.gather(*(guarded() for _ in range(repeats)))
        wall = time.perf_counter() - t0

    rows = []
    for r in [{**cold, "phase": "cold"}] + [{**r, "phase": "warm"} for r in results]:
        rows.append({
            "scenario": scen["name"], "path": scen["path"],
            "concurrency": concurrency,
            **{k: scen["meta"].get(k) for k in
               ("kind", "resolution", "region_bp", "cohort", "cohort_n")},
            **r,
        })

    ok = [r["elapsed"] for r in results if 200 <= r["status"] < 300]
    n503 = sum(1 for r in results if r["status"] == 503)
    n429 = sum(1 for r in results if r["status"] == 429)
    errs = sum(1 for r in results if r["error"] or r["status"] >= 400)

    summary = {
        "scenario": scen["name"],
        "kind": scen["meta"].get("kind"),
        "resolution": scen["meta"].get("resolution"),
        "region_bp": scen["meta"].get("region_bp"),
        "cohort": scen["meta"].get("cohort"),
        "cohort_n": scen["meta"].get("cohort_n"),
        "concurrency": concurrency,
        "n": len(results),
        "ok": len(ok),
        "cold_s": round(cold["elapsed"], 3),
        "p50_s": round(pct(ok, 0.50), 3) if ok else None,
        "p95_s": round(pct(ok, 0.95), 3) if ok else None,
        "p99_s": round(pct(ok, 0.99), 3) if ok else None,
        "mean_s": round(statistics.fmean(ok), 3) if ok else None,
        "rps": round(len(results) / wall, 2) if wall else None,
        "err_pct": round(100 * errs / len(results), 1) if results else None,
        "http_503": n503,
        "http_429": n429,
        "peak_mb": round(mon.peak_mb, 1) if mon.peak_mb else None,
        "resp_kb": round(statistics.fmean([r["bytes"] for r in results]) / 1024, 1)
                   if results else None,
    }
    return rows, summary


# --- reporting --------------------------------------------------------------

COLS = ["scenario", "kind", "cohort_n", "region_bp", "resolution", "concurrency",
        "n", "ok", "cold_s", "p50_s", "p95_s", "p99_s", "rps", "err_pct",
        "http_503", "peak_mb", "resp_kb"]


def write_outputs(raw: list[dict], summaries: list[dict], stamp: str,
                  base: str, notes: list[str]) -> tuple[Path, Path]:
    RESULTS.mkdir(exist_ok=True)
    raw_p = RESULTS / f"raw_{stamp}.csv"
    with raw_p.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(raw[0].keys()))
        w.writeheader()
        w.writerows(raw)

    md_p = RESULTS / f"summary_{stamp}.md"
    with md_p.open("w") as f:
        f.write(f"# chromAPI load test — {stamp}\n\n")
        f.write(f"Target: `{base}`\n\n")
        for n in notes:
            f.write(f"> {n}\n\n")
        f.write("| " + " | ".join(COLS) + " |\n")
        f.write("|" + "---|" * len(COLS) + "\n")
        for s in summaries:
            f.write("| " + " | ".join(
                "" if s.get(c) is None else str(s.get(c)) for c in COLS) + " |\n")

        f.write("\n## Recommended limits (derived)\n\n")

        # Pick the saturation knee, NOT "highest concurrency without 503s" — an
        # unguarded endpoint never returns 503, which would recommend the worst value.
        heavy = sorted([s for s in summaries if s["kind"] == "concurrency"],
                       key=lambda s: s["concurrency"])
        rec = None
        if heavy:
            base = heavy[0]
            base_p95 = base.get("p95_s") or 0
            best_rps = max((s.get("rps") or 0) for s in heavy)
            for s in heavy:
                p95, rps = s.get("p95_s") or 0, s.get("rps") or 0
                # Keep raising concurrency only while latency stays sane AND
                # throughput is still near the best observed.
                if base_p95 and p95 > 1.5 * base_p95:
                    break
                if rps < 0.9 * best_rps and s is not base:
                    break
                rec = s
            if rec:
                f.write(f"- Saturation knee at concurrency **{rec['concurrency']}** "
                        f"(p95 {rec['p95_s']}s, {rec['rps']} rps) → candidate "
                        f"`HEAVY_QUERY_LIMIT`\n")
                curve = ", ".join(
                    "c={}:{}rps/p95 {}s".format(s["concurrency"], s["rps"], s["p95_s"])
                    for s in heavy
                )
                f.write("  - throughput curve: " + curve + "\n")
            if any((s["http_503"] or 0) == 0 for s in heavy if s["concurrency"] > 4):
                f.write("  - ⚠️ no 503s at high concurrency — verify the endpoint is "
                        "actually wrapped in `run_guarded(heavy_semaphore, ...)`\n")

        # Size mem_limit from the *recommended* concurrency, not the worst run.
        peak_at_rec = rec.get("peak_mb") if rec else None
        peaks = [s["peak_mb"] for s in summaries if s.get("peak_mb")]
        if peak_at_rec:
            f.write(f"- Peak memory at the recommended concurrency: "
                    f"**{peak_at_rec:.0f} MiB** → `mem_limit` with headroom "
                    f"(e.g. {max(4, peak_at_rec * 3 / 1024):.0f}g). "
                    f"Max observed across all runs: {max(peaks):.0f} MiB.\n")
        elif peaks:
            f.write(f"- Peak container memory observed: **{max(peaks):.0f} MiB**\n")

        # Alert on healthy p95, not the pathological worst.
        healthy = [s["p95_s"] for s in summaries
                   if s.get("p95_s") and s["kind"] != "concurrency"]
        if healthy:
            f.write(f"- Worst p95 under normal (unsaturated) load: "
                    f"**{max(healthy):.2f}s** → alert threshold ~{max(healthy) * 2:.0f}s\n")
    return raw_p, md_p


# --- main -------------------------------------------------------------------

async def main() -> None:
    ap = argparse.ArgumentParser(description="chromAPI load test")
    ap.add_argument("--base-url", default="http://localhost:8080",
                    help="dev API base URL (default: %(default)s)")
    ap.add_argument("--repeats", type=int, default=5)
    ap.add_argument("--concurrency", type=int, default=1)
    ap.add_argument("--timeout", type=float, default=180.0)
    ap.add_argument("--container", default="hicverse-chromapi",
                    help="container name for memory sampling")
    ap.add_argument("--only", default="", help="substring filter on scenario name")
    ap.add_argument("--full", action="store_true", help="full cohort x region cross product")
    ap.add_argument("--smoke", action="store_true", help="tiny sanity run")
    ap.add_argument("--sweep", action="store_true",
                    help="run the concurrency sweep (1,2,4,8,16) on the heavy endpoint")
    ap.add_argument("--no-export", action="store_true", help="skip the async export job")
    args = ap.parse_args()

    base = args.base_url.rstrip("/")
    notes: list[str] = []
    if "localhost" in base or "127.0.0.1" in base:
        notes.append("Target is localhost — if this is an SSH tunnel, treat absolute "
                     "latency/throughput as tunnel-inflated and compare relatively; "
                     "`control_metadata` quantifies the overhead.")

    conn = aiohttp.TCPConnector(limit=64)
    # Origin matching the base URL, on every request.
    #
    # Several of the endpoints under test are gated by require_read_key /
    # require_export_key. Without an Origin header aiohttp looks like an external
    # programmatic caller, so once EXPORT_API_KEYS is set every gated scenario returns 401
    # and the run measures the rejection path rather than the query.
    #
    # This is the more faithful request, not a workaround: the benchmark exists to
    # characterise what the web UI experiences, and the UI is same-origin. It also keeps
    # the run independent of whatever per-key quota happens to be configured —
    # _require_api_key returns at the same-origin branch before any Redis check, so a low
    # API_READ_RATE_LIMIT cannot throttle the benchmark into measuring 429s.
    async with aiohttp.ClientSession(connector=conn, headers={"Origin": base}) as session:
        print(f"→ fetching metadata from {base} ...", flush=True)
        try:
            rows = await fetch_metadata(session, base)
        except Exception as e:
            sys.exit(f"Could not reach {base}/api/v1/metadata: {e}")
        print(f"  {len(rows)} samples in atlas", flush=True)

        cohorts = S.build_cohorts(rows)
        print("  cohorts:", ", ".join(
            f"{c['label']}(n={c['n_effective']})" for c in cohorts), flush=True)

        scens = S.build_scenarios(rows, full=args.full)
        if args.only:
            scens = [s for s in scens if args.only in s["name"]]
        if args.smoke:
            scens = scens[:3]
            args.repeats = min(args.repeats, 2)

        raw: list[dict] = []
        summaries: list[dict] = []

        for i, scen in enumerate(scens, 1):
            print(f"[{i}/{len(scens)}] {scen['name']} ...", end=" ", flush=True)
            r, s = await run_scenario(session, base, scen, args.repeats,
                                      args.concurrency, args.timeout, args.container)
            raw += r
            summaries.append(s)
            print(f"p50={s['p50_s']}s p95={s['p95_s']}s "
                  f"err={s['err_pct']}% peak={s['peak_mb']}MB", flush=True)

        # Concurrency sweep — empirically tests HEAVY_QUERY_LIMIT (expect 503s past it)
        if args.sweep and not args.smoke:
            heavy = S.heavy_scenario(rows)
            for c in (1, 2, 4, 8, 16):
                print(f"[sweep] concurrency={c} ...", end=" ", flush=True)
                r, s = await run_scenario(session, base, heavy, max(args.repeats, c * 2),
                                          c, args.timeout, args.container)
                raw += r
                summaries.append(s)
                print(f"p95={s['p95_s']}s 503s={s['http_503']} err={s['err_pct']}%",
                      flush=True)

        # Async Celery job — enqueue latency only (end-to-end polling is separate)
        if not args.no_export and not args.smoke:
            ids = [r["AtlasID"] for r in rows[:25] if r.get("AtlasID")]
            if ids:
                scen = S.export_scenario(ids)
                print(f"[export] enqueue {len(ids)} samples ...", end=" ", flush=True)
                r, s = await run_scenario(session, base, scen, 1, 1,
                                          args.timeout, args.container)
                raw += r
                summaries.append(s)
                print(f"{s['p50_s']}s status_ok={s['ok']}", flush=True)

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    raw_p, md_p = write_outputs(raw, summaries, stamp, base, notes)
    print(f"\nWrote:\n  {raw_p}\n  {md_p}")


if __name__ == "__main__":
    asyncio.run(main())
