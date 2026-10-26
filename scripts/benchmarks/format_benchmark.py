#!/usr/bin/env python3
"""Cohort region-query benchmark: .mcool (cooler) vs .hic (straw) vs the Parquet DB.

The question is identical across arms: for a cohort of N samples, return every raw
intra-chromosomal pixel in a square region (upper triangle) as one table. That is what
chromAPI's region query does — the Parquet arm reuses the predicate from
chromapi/services/region.py::_scan_region_data verbatim.

Library-level on purpose: it measures the storage engines, not HTTP or S3.

Before timing anything, every config is checked for equivalence: per sample, all arms
must return the same pixel count and the same raw total. Timings of different answers
are meaningless, so a mismatch aborts. This doubles as a DB-vs-source round-trip check.

Caveat: the OS page cache cannot be dropped without root. "first" is the first repeat
(coldest available), "median" is over the remaining repeats. Random cohorts are redrawn
per repeat so they cannot all be cache hits.

Author: Karol Piera
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import random
import resource
import statistics
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

# Match production (core/limits.py comment: HEAVY_QUERY_LIMIT x POLARS_MAX_THREADS).
os.environ.setdefault("POLARS_MAX_THREADS", "4")

import cooler  # noqa: E402
import hicstraw  # noqa: E402
import polars as pl  # noqa: E402

DATA = Path(os.environ.get("HV_DATA", "/mnt/ndata/karol/hicVerse/data"))
DEFAULTS = dict(
    mcool_dir=DATA / "release2/maps/master_mcool",
    hic_dir=DATA / "release2/maps/master_hic",
    pq_db=DATA / "parquet_database/pq_db",
    bin_dir=DATA / "hv_metadata/bin_tables",
    id_map=DATA / "hv_metadata/lookup_tables/AtlasID_to_chromAPI.json",
    meta=DATA / "hv_metadata/MasterTable_full_metadata.csv",
)

# Must equal chromapi/config.py PARQUET_GROUP_SIZE; verified against the shards at
# startup rather than trusted (see notes/critical.org, "three sources of truth").
GROUP_SIZE = {"100kbp": 200, "50kbp": 100, "10kbp": 50}
RES_BP = {"10kbp": 10_000, "50kbp": 50_000, "100kbp": 100_000}

# (resolution, region size) — the load-test caps and one below.
GRID_REGIONS = [("10kbp", 1_000_000), ("10kbp", 2_000_000),
                ("50kbp", 5_000_000), ("50kbp", 10_000_000)]
GRID_N = [1, 10, 50, 100, 150, 250]
CHROM = "chr7"
REGION_START = 50_000_000   # gene-dense, away from centromere and telomeres


# ── arms ──────────────────────────────────────────────────────────────────────
# Each returns {AtlasID: (n_pixels, raw_total)} plus the concatenated row count, so the
# equivalence check and the timing run use exactly the same code path.

def arm_cooler(ctx, samples, chrom, start, end, res):
    region = f"{chrom}:{start}-{end}"
    out, rows = {}, 0
    for s in samples:
        c = cooler.Cooler(f"{ctx['mcool_dir']}/{s}.mcool::resolutions/{RES_BP[res]}")
        px = c.matrix(balance=False, as_pixels=True).fetch(region)
        px = px[px["bin1_id"] <= px["bin2_id"]]          # upper triangle
        out[s] = (len(px), int(px["count"].sum()))
        rows += len(px)
    return out, rows


def arm_straw(ctx, samples, chrom, start, end, res):
    bp = RES_BP[res]
    # straw is inclusive on both ends and bins by start coordinate; match the
    # half-open [start, end) region the other arms use.
    s0, e0 = start, end - bp
    out, rows = {}, 0
    for s in samples:
        h = hicstraw.HiCFile(f"{ctx['hic_dir']}/{s}.hic")
        if bp not in h.getResolutions():
            # hicstraw reports an unopenable file on stderr and hands back an empty
            # object instead of raising; without this the arm reads as "0 contacts".
            raise RuntimeError(f"straw could not read {s}.hic at {bp} bp")
        mzd = h.getMatrixZoomData(chrom, chrom, "observed", "NONE", "BP", bp)
        recs = mzd.getRecords(s0, e0, s0, e0)
        n = 0
        tot = 0.0
        for r in recs:
            if r.binX <= r.binY and r.counts > 0:
                n += 1
                tot += r.counts
        out[s] = (n, int(round(tot)))
        rows += n
    return out, rows


def _store_query(ctx, samples, chrom, start, end, res):
    """Shard list, bin bounds and max distance — identical for every engine on the store."""
    ids = [ctx["id_map"][s] for s in samples]
    bins = ctx["bins"][res]
    sel = bins.filter((pl.col("chrom") == chrom) & (pl.col("start") < end)
                      & (pl.col("end") > start))
    bmin, bmax = int(sel["BinID"].min()), int(sel["BinID"].max())
    g = GROUP_SIZE[res]
    paths = sorted({str(ctx["pq_db"] / res / chrom / f"group_{cid // g:03d}.parquet")
                    for cid in ids})
    return ids, paths, bmin, bmax, bmax - bmin


def _per_sample(ctx, samples, rows):
    """rows: iterable of (ChromAPI_ID, n_pixels, raw_total) -> {AtlasID: (n, total)}."""
    by_id = {cid: (int(n), int(round(t))) for cid, n, t in rows}
    return {s: by_id.get(ctx["id_map"][s], (0, 0)) for s in samples}


def arm_parquet(ctx, samples, chrom, start, end, res):
    ids, paths, bmin, bmax, max_dist = _store_query(ctx, samples, chrom, start, end, res)
    # Predicate copied from chromapi/services/region.py::_scan_region_data.
    df = (
        pl.scan_parquet(paths)
        .filter(
            pl.col("ChromAPI_ID").is_in(ids)
            & (pl.col("BinID1") >= bmin) & (pl.col("BinID1") <= bmax)
            & (pl.col("BinID2") >= bmin) & (pl.col("BinID2") <= bmax)
            & (pl.col("dist") <= max_dist)
            & (pl.col("RawCount") > 0)
        )
        .select("ChromAPI_ID", "RawCount")
        .collect()
    )
    agg = df.group_by("ChromAPI_ID").agg(pl.len().alias("n"),
                                         pl.col("RawCount").sum().alias("t"))
    ctx["_last_shards"] = len(paths)
    return _per_sample(ctx, samples, agg.iter_rows()), df.height


def arm_duckdb(ctx, samples, chrom, start, end, res):
    """Same shards, same predicate, different engine.

    If this tracks the Polars arm, the speed comes from the layout (cohort-sharded,
    distance-sorted row groups), not from a particular query engine.
    Threads pinned to POLARS_MAX_THREADS so the two engines get equal hardware.
    """
    import duckdb
    ids, paths, bmin, bmax, max_dist = _store_query(ctx, samples, chrom, start, end, res)
    con = duckdb.connect()
    con.execute(f"SET threads = {int(os.environ['POLARS_MAX_THREADS'])}")
    # Materialise the full pixel table, like the other arms, then aggregate for the
    # equivalence check — aggregating in SQL alone would let DuckDB skip the
    # materialisation and make it look artificially fast.
    # A literal IN list, not IN (SELECT UNNEST(?)): the subquery form measured ~12% slower
    # (5.1 vs 4.5 s, N=100 random, 1 Mb) because it is planned as a join rather than a
    # filter. The IDs are ints from our own id map, so inlining them is safe.
    id_list = ",".join(str(int(i)) for i in ids)
    df = con.execute(
        f"""
        SELECT ChromAPI_ID, RawCount
        FROM read_parquet(?)
        WHERE ChromAPI_ID IN ({id_list})
          AND BinID1 BETWEEN ? AND ? AND BinID2 BETWEEN ? AND ?
          AND dist <= ? AND RawCount > 0
        """,
        [paths, bmin, bmax, bmin, bmax, max_dist],
    ).fetch_arrow_table()
    con.close()
    t = pl.from_arrow(df)
    agg = t.group_by("ChromAPI_ID").agg(pl.len(), pl.col("RawCount").sum())
    ctx["_last_shards"] = len(paths)
    return _per_sample(ctx, samples, agg.iter_rows()), t.height


ARMS = {"cooler": arm_cooler, "straw": arm_straw, "parquet": arm_parquet,
        "duckdb": arm_duckdb}


# ── setup ─────────────────────────────────────────────────────────────────────

def load_ctx(a):
    ctx = {k: Path(getattr(a, k)) for k in DEFAULTS}
    ctx["id_map"] = json.loads(Path(a.id_map).read_text())
    ctx["bins"] = {
        r: pl.read_csv(ctx["bin_dir"] / f"bins_{r}.tsv", separator="\t", has_header=False,
                       new_columns=["BinID", "chrom", "start", "end"])
        for r in RES_BP
    }
    lineage = {}
    with open(a.meta) as f:
        for row in csv.DictReader(f):
            lineage[row["AtlasID"]] = row["AtlasCellLineage"]
    local_fs = os.stat(ctx["pq_db"]).st_dev
    have = set()
    for s in ctx["id_map"]:
        m, h = ctx["mcool_dir"] / f"{s}.mcool", ctx["hic_dir"] / f"{s}.hic"
        if not (m.exists() and h.exists()):
            continue
        # The release-1 .hic originals resolve to an NFS mount; timing straw over the
        # network against cooler/Parquet on local disk would measure the network.
        if not a.allow_network and not (os.stat(m).st_dev == os.stat(h).st_dev == local_fs):
            continue
        have.add(s)
    ctx["samples"] = sorted(have)
    ctx["lineage"] = {s: lineage.get(s, "") for s in have}
    verify_group_size(ctx)
    return ctx


def verify_group_size(ctx):
    """A wrong group size reads a valid shard for the wrong group and finds nothing."""
    import pyarrow.parquet as pq
    for res, g in GROUP_SIZE.items():
        f = ctx["pq_db"] / res / CHROM / "group_001.parquet"
        if not f.exists():
            continue
        stats = [pq.ParquetFile(f).metadata.row_group(i).column(6).statistics
                 for i in (0,)]
        lo = stats[0].min
        if not (g <= lo < 2 * g):
            sys.exit(f"group size mismatch at {res}: group_001 holds ID {lo}, expected [{g},{2*g})")


def pick_cohort(ctx, n, kind, rng):
    pool = ctx["samples"]
    if kind == "random":
        return sorted(rng.sample(pool, n))
    # lineage: the largest lineage that can supply n, its lowest-ID members — the
    # contiguous run lineage-ordered IDs are designed to produce.
    by = defaultdict(list)
    for s in pool:
        by[ctx["lineage"][s]].append(s)
    for lin, members in sorted(by.items(), key=lambda kv: -len(kv[1])):
        if len(members) >= n:
            return sorted(sorted(members, key=lambda s: ctx["id_map"][s])[:n])
    # No single lineage is large enough (locally the biggest is Lymphoid, 157). Fall
    # back to the n lowest IDs overall: still a contiguous ID run spanning neighbouring
    # lineages, which is what the contiguous-vs-scattered shard comparison needs.
    if n <= len(pool):
        return sorted(sorted(pool, key=lambda s: ctx["id_map"][s])[:n])
    return None


# ── run ───────────────────────────────────────────────────────────────────────

def _child(q, arm, ctx, cohort, chrom, start, end, res):
    ctx["_last_shards"] = ""
    t0 = time.perf_counter()
    per, nrows = ARMS[arm](ctx, cohort, chrom, start, end, res)
    dt = time.perf_counter() - t0
    q.put((per, nrows, dt, resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024,
           ctx["_last_shards"]))


def run_isolated(arm, ctx, cohort, chrom, start, end, res):
    """Run one arm in a fresh child process, so each gets its own peak RSS.

    ru_maxrss on the parent only ever rises, so measuring in-process would credit every
    arm with the worst peak seen so far.

    spawn, not fork: the parent has already used Polars (bin tables), and forking a
    process with a live Polars thread pool deadlocks the child on an inherited lock --
    observed here as a parquet child asleep at 0% CPU indefinitely. Spawn costs an
    interpreter start-up, which is outside the timed region.
    """
    import multiprocessing as mp
    mpc = mp.get_context("spawn")
    q = mpc.SimpleQueue()
    pr = mpc.Process(target=_child, args=(q, arm, ctx, cohort, chrom, start, end, res))
    pr.start()
    out = q.get()
    pr.join()
    if pr.exitcode != 0:
        sys.exit(f"{arm} child failed (exit {pr.exitcode})")
    return out


def check_equivalent(results, cfg):
    names = list(results)
    ref = results[names[0]]
    for other in names[1:]:
        for s, v in ref.items():
            if results[other].get(s) != v:
                sys.exit(f"MISMATCH {cfg}: sample {s}: {names[0]}={v} "
                         f"{other}={results[other].get(s)} — aborting, timings would be meaningless")


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    for k, v in DEFAULTS.items():
        p.add_argument(f"--{k.replace('_', '-')}", dest=k, default=str(v))
    p.add_argument("--n", type=int, nargs="+", default=GRID_N)
    p.add_argument("--res", nargs="+", default=None, help="restrict to these resolutions")
    p.add_argument("--cohort", nargs="+", default=["lineage", "random"])
    import importlib.util
    available = [k for k in ARMS if k != "duckdb" or importlib.util.find_spec("duckdb")]
    p.add_argument("--arms", nargs="+", default=available,
                   help="default: every arm whose library is installed")
    p.add_argument("--repeats", type=int, default=5)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--allow-network", action="store_true",
                   help="include samples whose files live on another filesystem (e.g. NFS)")
    p.add_argument("--smoke", action="store_true", help="N=1,10 @ 50kbp 5Mb, 2 repeats")
    p.add_argument("--out", default=str(Path(__file__).parent / "results"))
    a = p.parse_args()

    regions = GRID_REGIONS
    if a.smoke:
        a.n, a.repeats, regions = [1, 10], 2, [("50kbp", 5_000_000)]
    if a.res:
        regions = [r for r in regions if r[0] in a.res]

    ctx = load_ctx(a)
    rng = random.Random(a.seed)
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    raw_path = out / f"raw_{stamp}.csv"
    print(f"{len(ctx['samples'])} samples with both formats; writing {raw_path}")

    fields = ["arm", "res", "region_bp", "n", "cohort", "repeat", "seconds", "peak_mb",
              "pixels", "raw_total", "shards", "samples"]
    rows = []
    with open(raw_path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields); w.writeheader()
        for res, size in regions:
            start, end = REGION_START, REGION_START + size
            for n in a.n:
                for kind in a.cohort:
                    for rep in range(a.repeats):
                        # lineage cohorts are deterministic; random ones redrawn per repeat
                        cohort = pick_cohort(ctx, n, kind, rng)
                        if cohort is None:
                            print(f"  skip {res} n={n} {kind}: only {len(ctx['samples'])} local samples")
                            break
                        label = kind
                        if kind == "lineage" and len({ctx["lineage"][s] for s in cohort}) > 1:
                            label = "contiguous"   # lowest-ID run spanning lineages
                        cfg = f"{res} {size//1000}kb n={n} {label} rep={rep}"
                        results = {}
                        for arm in a.arms:
                            per, nrows, dt, mb, shards = run_isolated(
                                arm, ctx, cohort, CHROM, start, end, res)
                            results[arm] = per
                            r = dict(arm=arm, res=res, region_bp=size, n=n, cohort=label,
                                     repeat=rep, seconds=round(dt, 4), peak_mb=round(mb),
                                     pixels=nrows, raw_total=sum(v[1] for v in per.values()),
                                     shards=shards, samples=";".join(cohort))
                            w.writerow(r); fh.flush(); rows.append(r)
                        check_equivalent(results, cfg)
                        print(f"  {cfg:34s} " + "  ".join(
                            f"{r['arm']}={r['seconds']:.2f}s" for r in rows[-len(a.arms):]))
    write_summary(rows, out / f"summary_{stamp}.md", a)


def write_summary(rows, path, a):
    groups = defaultdict(list)
    for r in rows:
        groups[(r["res"], r["region_bp"], r["n"], r["cohort"], r["arm"])].append(r)
    lines = [f"# Format benchmark — {path.stem.split('_', 1)[1]}", "",
             f"POLARS_MAX_THREADS={os.environ['POLARS_MAX_THREADS']}, repeats={a.repeats}. "
             "Page cache not dropped: `first` is the first repeat, `median` the rest.", "",
             "| res | region | n | cohort | arm | first_s | median_s | shards | pixels | time ÷ parquet (<1 = faster than parquet) |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    keys = sorted({k[:4] for k in groups})
    for k in keys:
        pq_med = None
        if (*k, "parquet") in groups:
            g = groups[(*k, "parquet")]
            pq_med = statistics.median([r["seconds"] for r in g[1:] or g])
        for arm in a.arms:
            g = groups.get((*k, arm))
            if not g:
                continue
            med = statistics.median([r["seconds"] for r in g[1:] or g])
            ratio = f"{med / pq_med:.1f}x" if pq_med and arm != "parquet" else ""
            lines.append(f"| {k[0]} | {k[1]//1000} kb | {k[2]} | {k[3]} | {arm} | "
                         f"{g[0]['seconds']:.2f} | {med:.2f} | {g[0]['shards']} | "
                         f"{g[0]['pixels']} | {ratio} |")
    path.write_text("\n".join(lines) + "\n")
    print(f"summary -> {path}")


if __name__ == "__main__":
    main()
