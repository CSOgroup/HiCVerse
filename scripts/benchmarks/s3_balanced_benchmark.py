#!/usr/bin/env python3
"""Test 1 — serving *normalised* contacts from object storage.

For a lineage cohort of N samples, return the balanced contact matrix for one region,
read from S3, the way each format ships it:

  cooler   .mcool on S3, balanced on read with its ICE weights  (s3fs -> h5py -> cooler)
  parquet  the hicVerse store on S3, pre-stored KR values       (polars, chromAPI's S3 options)

ICE and KR are different algorithms on purpose: this measures what serving a normalised
matrix costs in each format, not whether the two normalisations agree. Their agreement
(Spearman per sample) is reported for information, never used as a gate.

The gate is what both arms must agree on exactly — the contacts themselves: per sample,
the same nonzero pixel count and the same raw-count total. That proves both read the
same data before any timing is trusted.

Fairness:
  - Same endpoint, same read-only profile, same region, same samples.
  - cooler fetches with a thread pool the size of POLARS_MAX_THREADS, so it is not
    penalised for being sequential. --cooler-workers 1 gives the naive case.
  - Arm order alternates per repeat, so a slow minute on the shared network does not
    always land on the same arm.

Cohorts are lineage-ordered and nested: the first N samples (by ChromAPI_ID) of one
lineage, so each N is a superset of the previous one and the curve reflects size alone.

Author: Karol Piera
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import platform
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

os.environ.setdefault("POLARS_MAX_THREADS", "4")

import cooler  # noqa: E402
import h5py  # noqa: E402
import polars as pl  # noqa: E402
import s3fs  # noqa: E402

DATA = Path(os.environ.get("HV_META", "/mnt/ndata/karol/hicVerse/data/hv_metadata"))
ENDPOINT = os.environ.get("S3HV_ENDPOINT", "http://scl-s3.unil.ch")
BUCKET = os.environ.get("S3HV_BUCKET", "recn-fac-fbm-dbc-gciriell-hicverse")
PROFILE = os.environ.get("AWS_HV_PROFILE_R", "hicverse-r")       # read-only
MCOOL = f"{BUCKET}/cold/v2/mcool"
PQ_DB = f"s3://{BUCKET}/hot/db_parquet_v2"
RES, RES_BP, GROUP = "10kbp", 10_000, 50     # GROUP == chromapi PARQUET_GROUP_SIZE["10kbp"]
CHROM, START, END = "chr7", 50_000_000, 52_000_000   # 2 Mb, the API's 10 kb region cap


def load():
    ids = json.loads((DATA / "lookup_tables/AtlasID_to_chromAPI.json").read_text())
    with open(DATA / "MasterTable_full_metadata.csv") as f:
        lin = {r["AtlasID"]: r["AtlasCellLineage"] for r in csv.DictReader(f)}
    bins = pl.read_csv(DATA / "bin_tables/bins_10kbp.tsv", separator="\t", has_header=False,
                       new_columns=["BinID", "chrom", "start", "end"])
    return ids, lin, bins


def lineage_cohort(ids, lin, lineage, n):
    members = sorted((s for s in ids if lin.get(s) == lineage), key=lambda s: ids[s])
    if len(members) < n:
        sys.exit(f"{lineage} has only {len(members)} samples, need {n}")
    return members[:n]


# ── arms ──────────────────────────────────────────────────────────────────────

# s3fs defaults to 50 MB blocks, so every small HDF5 lookup drags 50 MB over the network.
# Measured on this endpoint, one sample / 2 Mb / 10 kb: default 8.4-16.8 s, readahead
# 64 KB-1 MB 0.51-0.65 s, blockcache 256 KB 0.37-0.40 s. cooler gets its best setting:
# a format comparison is meaningless if one arm runs with defaults that cost 30x.
S3FS_OPEN = {"block_size": 256 * 1024, "cache_type": "blockcache"}


def _cooler_one(fs, s):
    with fs.open(f"{MCOOL}/{s}.mcool", "rb", **S3FS_OPEN) as fh, h5py.File(fh, "r") as h5:
        px = (cooler.Cooler(h5[f"resolutions/{RES_BP}"])
              .matrix(balance=True, as_pixels=True, join=True)
              .fetch(f"{CHROM}:{START}-{END}"))
    px = px[(px["start1"] <= px["start2"]) & (px["count"] > 0)]       # upper triangle
    return s, px[["start1", "start2", "count", "balanced"]]


def arm_cooler(ids, bins, samples, workers):
    fs = s3fs.S3FileSystem(profile=PROFILE, client_kwargs={"endpoint_url": ENDPOINT})
    with ThreadPoolExecutor(max_workers=workers) as ex:
        res = dict(ex.map(lambda s: _cooler_one(fs, s), samples))
    per = {s: (len(df), int(df["count"].sum())) for s, df in res.items()}
    return per, res, len(samples)                            # files opened


def arm_parquet(ids, bins, samples, _workers):
    sel = bins.filter((pl.col("chrom") == CHROM) & (pl.col("start") < END) & (pl.col("end") > START))
    bmin, bmax = int(sel["BinID"].min()), int(sel["BinID"].max())
    chr_first = int(bins.filter(pl.col("chrom") == CHROM)["BinID"].min())
    cids = [ids[s] for s in samples]
    paths = sorted({f"{PQ_DB}/{RES}/{CHROM}/group_{c // GROUP:03d}.parquet" for c in cids})
    # Same predicate as chromapi/services/region.py::_scan_region_data.
    df = (
        pl.scan_parquet(paths, storage_options={"endpoint_url": ENDPOINT, "profile": PROFILE})
        .filter(pl.col("ChromAPI_ID").is_in(cids)
                & (pl.col("BinID1") >= bmin) & (pl.col("BinID1") <= bmax)
                & (pl.col("BinID2") >= bmin) & (pl.col("BinID2") <= bmax)
                & (pl.col("dist") <= bmax - bmin) & (pl.col("RawCount") > 0))
        .select("ChromAPI_ID", "BinID1", "BinID2", "RawCount", "BalancedCount")
        .collect()
    )
    inv = {ids[s]: s for s in samples}
    per, frames = {}, {}
    for (cid,), g in df.group_by("ChromAPI_ID"):
        s = inv[cid]
        per[s] = (g.height, int(round(g["RawCount"].sum())))
        frames[s] = g.with_columns(((pl.col("BinID1") - chr_first) * RES_BP).alias("start1"),
                                   ((pl.col("BinID2") - chr_first) * RES_BP).alias("start2"))
    for s in samples:
        per.setdefault(s, (0, 0))
    return per, frames, len(paths)                           # shards read


ARMS = {"cooler": arm_cooler, "parquet": arm_parquet}


def ice_kr_spearman(cool_df, pq_df):
    """Agreement between the two normalisations on the same pixels — information only."""
    if pq_df is None:
        return None
    a = pl.from_pandas(cool_df).select(pl.col("start1").cast(pl.Int64),
                                       pl.col("start2").cast(pl.Int64), "balanced")
    b = pq_df.select(pl.col("start1").cast(pl.Int64), pl.col("start2").cast(pl.Int64),
                     "BalancedCount")
    j = (a.join(b, on=["start1", "start2"]).drop_nulls()
          .filter(pl.col("balanced").is_not_nan() & pl.col("BalancedCount").is_not_nan()))
    if j.height < 3:
        return None
    return j.select(pl.corr("balanced", "BalancedCount", method="spearman")).item()


def versions():
    return {m.__name__: getattr(m, "__version__", "?") for m in (cooler, h5py, pl, s3fs)} | {
        "python": platform.python_version()}


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--n", type=int, nargs="+", default=[10, 50, 100, 200])
    p.add_argument("--lineage", default="Lymphoid")
    p.add_argument("--repeats", type=int, default=3)
    p.add_argument("--cooler-workers", type=int, default=int(os.environ["POLARS_MAX_THREADS"]))
    p.add_argument("--out", default=str(Path(__file__).parent / "results" / "s3_test1"))
    a = p.parse_args()

    ids, lin, bins = load()
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    meta = {"stamp": stamp, "region": f"{CHROM}:{START}-{END}", "res": RES, "lineage": a.lineage,
            "polars_threads": os.environ["POLARS_MAX_THREADS"], "cooler_workers": a.cooler_workers,
            "endpoint": ENDPOINT, "s3fs_open": S3FS_OPEN, "versions": versions()}
    (out / f"meta_{stamp}.json").write_text(json.dumps(meta, indent=2))
    print(json.dumps(meta), flush=True)

    rows = []
    with open(out / f"raw_{stamp}.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["arm", "n", "repeat", "seconds", "units_read", "pixels",
                                           "raw_total", "ice_kr_spearman_median"])
        w.writeheader()
        for n in a.n:
            cohort = lineage_cohort(ids, lin, a.lineage, n)
            for rep in range(a.repeats):
                order = list(ARMS) if rep % 2 == 0 else list(ARMS)[::-1]
                got = {}
                for arm in order:
                    t0 = time.perf_counter()
                    per, frames, units = ARMS[arm](ids, bins, cohort, a.cooler_workers)
                    got[arm] = (per, frames, units, time.perf_counter() - t0)
                for s in cohort:   # gate: identical contacts, per sample
                    if got["cooler"][0][s] != got["parquet"][0][s]:
                        sys.exit(f"MISMATCH n={n} rep={rep} {s}: cooler={got['cooler'][0][s]} "
                                 f"parquet={got['parquet'][0][s]} — aborting")
                rhos = [ice_kr_spearman(got["cooler"][1][s], got["parquet"][1].get(s))
                        for s in cohort[:10]]
                rhos = [r for r in rhos if r is not None]
                rho = statistics.median(rhos) if rhos else None
                for arm in ARMS:
                    per, _, units, dt = got[arm]
                    r = dict(arm=arm, n=n, repeat=rep, seconds=round(dt, 3), units_read=units,
                             pixels=sum(v[0] for v in per.values()),
                             raw_total=sum(v[1] for v in per.values()),
                             ice_kr_spearman_median=round(rho, 3) if rho is not None else "")
                    w.writerow(r); fh.flush(); rows.append(r)
                print(f"  n={n:3d} rep={rep}  cooler={got['cooler'][3]:7.2f}s ({len(cohort)} files)"
                      f"  parquet={got['parquet'][3]:6.2f}s ({got['parquet'][2]} shards)"
                      f"  ICE~KR rho={rho if rho is None else round(rho, 3)}", flush=True)

    lines = [f"# S3 test 1 — normalised region, {meta['region']} @ {RES}, {a.lineage}", "",
             f"cooler: ICE balanced on read, {a.cooler_workers} parallel workers, s3fs {S3FS_OPEN}. parquet: stored KR, "
             f"POLARS_MAX_THREADS={meta['polars_threads']}. Endpoint {ENDPOINT}. "
             f"Median of {a.repeats} repeats, arm order alternating.", "",
             "| n | cooler median s | parquet median s | cooler ÷ parquet | files opened | shards read | ICE~KR ρ |",
             "|---|---|---|---|---|---|---|"]
    for n in a.n:
        c = [r for r in rows if r["n"] == n and r["arm"] == "cooler"]
        q = [r for r in rows if r["n"] == n and r["arm"] == "parquet"]
        cm = statistics.median(r["seconds"] for r in c)
        qm = statistics.median(r["seconds"] for r in q)
        lines.append(f"| {n} | {cm:.2f} | {qm:.2f} | {cm / qm:.1f}× | {c[0]['units_read']} | "
                     f"{q[0]['units_read']} | {q[0]['ice_kr_spearman_median']} |")
    (out / f"summary_{stamp}.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
