#!/usr/bin/env python3
"""Extract per-sample KR_OE at every loop anchor, and pivot it to a loop x sample matrix.

Release 1 answered this question from the *grouped* parquet DB
(`chromapi/tmp/loopAt10kbp.py`), which forced the whole band_id/band_bucket chunking scheme:
the group files are partitioned by sample id and sorted by distance band, so pulling 663k
scattered loop pixels meant walking bands and slicing loop keys into 4-5k chunks.

This script reads the *sample-level* parquets instead --
`hic_pq_samples/10k/{AtlasID}_10kbp.parquet`, one file per sample, all chromosomes. That
removes the banding machinery (each sample is one file, so a single inner join on the bin
pair does it) and, more importantly, removes the ChromAPI_ID question entirely: identity
comes from the *filename*, so nothing consults an id map and the release-2 id
reconciliation is not a prerequisite for this extraction. ChromAPI_ID is still recorded,
but it is read from the master table, which is the authority.

Three stages:

    catalogue   loops.tsv (x) bin table -> loops.parquet + samples.tsv
    long        per sample:  sample parquet (x) loop keys -> long/{AtlasID}.parquet
    wide        per chrom:   1040 shards          -> wide/{chrom}.parquet
    coverage    per sample:  1040 shards          -> coverage.tsv

`loopID` in the source catalogue is NOT globally unique -- it restarts at 0 on every
chromosome (663,138 rows, 63,056 distinct values), which was harmless in release 1 because
its outputs were per-chromosome files. A genome-wide matrix keyed on it would silently
collapse 23 different loops into one row. So a global `anchor_id` is the key everywhere,
and `loopID` is carried in loops.parquet ONLY -- kept because it is the integer join back
into `data/release1/features/master_loops/by_chrom_parquet_OE/`, excluded from the shards
and matrices so nothing downstream can group on it by accident.

A null cell in the wide matrix means the loop had no observed contact in that sample. It is
NOT a zero and must not be averaged as one. A second null exists -- KR balancing failed for
that bin pair, which is 0.008% of rows in SCA00001 but 8.4% in SCA00500 -- and those carry a
RawCount with a null KR_OE. The wide matrix cannot tell the two apart; the long shards can,
which is why they are kept rather than deleted after the pivot.

Usage:
    python3 scripts/utils/extract_loop_kroe.py \\
        --out data/release2/features/master_loops --workers 6

    python3 scripts/utils/extract_loop_kroe.py --out ... --stage wide --overwrite
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

DEF_LOOPS = REPO / "data/release1/features/master_loops/loops_autoX_loopID.tsv"
DEF_BINS = REPO / "data/hv_metadata/bin_tables/bins_10kbp.parquet"
DEF_MASTER = REPO / "data/release2/metadata/master/MasterTable_full_metadata.csv"
DEF_SAMPLES = Path("/mnt/pdata/karol/hicVerse/hic_pq_samples/10k")

RESOLUTION = "10kbp"
CHROMS = [f"chr{i}" for i in range(1, 23)] + ["chrX"]

# Annotation carried in samples.tsv. The wide matrices are one column per sample, so the
# sample *is* the column and its metadata belongs in a sidecar -- release 1 repeated
# AtlasCellLineage on all ~390M long rows, which is the same fact 390 million times.
# No ChromAPI_ID: it is a backend shard address, not metadata, and it is gone from the
# master — its authority is lookup_tables/AtlasID_to_chromAPI.json. AtlasID is the
# identifier a sidecar should carry, and the one this extraction keys on anyway.
ANNOT_COLUMNS = [
    "AtlasID", "AtlasEntry", "AtlasCellLineage", "AtlasCellType",
    "AtlasTissue", "AtlasSampleType", "DiseaseType", "CancerType",
    "Source", "total_cis_contacts",
]


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", required=True, type=Path,
                   help="destination root; loops.parquet, samples.tsv, long/, wide/ go here")
    p.add_argument("--loops", type=Path, default=DEF_LOOPS, help="loop catalogue TSV")
    p.add_argument("--bins", type=Path, default=DEF_BINS, help="10kbp bin table parquet")
    p.add_argument("--master", type=Path, default=DEF_MASTER, help="release-2 master table")
    p.add_argument("--samples-dir", type=Path, default=DEF_SAMPLES,
                   help="directory of {AtlasID}_10kbp.parquet")
    p.add_argument("--stage", default="all",
                   choices=["all", "catalogue", "long", "wide", "coverage"],
                   help="run one stage only (default: all three in order)")
    p.add_argument("--samples", default="",
                   help="comma-separated AtlasID subset for the long stage")
    p.add_argument("--chromosomes", default=",".join(CHROMS),
                   help="comma-separated subset for the wide stage")
    p.add_argument("--scratch", default=None,
                   help="local directory to stage inputs through (default: {out}/.scratch; "
                        "pass an empty string to read the NFS inputs in place)")
    p.add_argument("--workers", type=int, default=6,
                   help="worker processes (default 6; each is capped to a few polars threads)")
    p.add_argument("--overwrite", action="store_true",
                   help="rewrite outputs that already exist (default: skip them)")
    p.add_argument("--dry-run", action="store_true",
                   help="report what would be built, write nothing")
    return p.parse_args()


# ----------------------------------------------------------------------------------------
# stage 1: catalogue
# ----------------------------------------------------------------------------------------

def build_catalogue(args) -> "pl.DataFrame":
    """loops.parquet: the loop list with a global anchor_id and its resolved bin pair."""
    import polars as pl

    loops = pl.read_csv(args.loops, separator="\t")
    bins = (pl.read_parquet(args.bins)
              .with_columns(pl.col("chrom").cast(pl.Utf8))
              .select("BinID", "chrom", "start"))

    trans = loops.filter(pl.col("chrom1") != pl.col("chrom2")).height
    if trans:
        raise SystemExit(f"catalogue holds {trans} trans loops; this extractor is cis-only")

    # Ordered by chromosome then position so each chromosome occupies a *contiguous*
    # anchor_id range. The wide stage relies on that: it turns "which rows belong to chr7"
    # into an integer range predicate the shards can push down, and lets a row's matrix
    # position be `anchor_id - lo` with no lookup table.
    order = {c: i for i, c in enumerate(CHROMS)}
    unknown = sorted(set(loops["chrom1"].to_list()) - set(order))
    if unknown:
        raise SystemExit(f"catalogue holds chromosomes outside chr1-22,X: {unknown}")

    cat = (
        loops
        .with_columns(pl.col("chrom1").replace_strict(order, return_dtype=pl.Int32)
                        .alias("_ord"))
        .sort(["_ord", "start1", "start2"])
        .drop("_ord")
        .with_row_index("anchor_id")
        .with_columns(pl.col("anchor_id").cast(pl.Int32))
    )

    cat = (
        cat.join(bins.rename({"chrom": "chrom1", "start": "start1", "BinID": "BinID1"}),
                 on=["chrom1", "start1"], how="left")
           .join(bins.rename({"chrom": "chrom2", "start": "start2", "BinID": "BinID2"}),
                 on=["chrom2", "start2"], how="left")
    )

    unmapped = cat.filter(pl.col("BinID1").is_null() | pl.col("BinID2").is_null()).height
    if unmapped:
        raise SystemExit(f"{unmapped} anchors do not exist in {args.bins}; wrong bin table?")

    cat = cat.with_columns(
        pl.col("BinID1").cast(pl.Int32),
        pl.col("BinID2").cast(pl.Int32),
        (pl.col("start2") - pl.col("start1")).cast(pl.Int32).alias("dist_bp"),
    ).select("anchor_id", "loopID", "chrom1", "start1", "end1",
             "chrom2", "start2", "end2", "BinID1", "BinID2", "dist_bp")

    # The join in the long stage is on the ordered pair, so an unordered catalogue row would
    # silently never match. Cheap to assert, invisible if it goes wrong.
    if not (cat["BinID1"] < cat["BinID2"]).all():
        raise SystemExit("catalogue has anchors with BinID1 >= BinID2; cannot join upper "
                         "triangle")
    return cat


def build_samples_table(args) -> "pl.DataFrame":
    """samples.tsv: the wide matrices' column order, with annotation, from the master."""
    import polars as pl

    m = pl.read_csv(args.master, infer_schema_length=5000)
    have = [c for c in ANNOT_COLUMNS if c in m.columns]
    missing = [c for c in ANNOT_COLUMNS if c not in m.columns]
    if "AtlasID" in missing:
        raise SystemExit(f"master lacks required columns: {missing}")
    if missing:
        print(f"  note: master lacks {missing}; omitted from samples.tsv")

    on_disk = {p.name.split("_")[0] for p in args.samples_dir.glob(f"*_{RESOLUTION}.parquet")}
    in_master = set(m["AtlasID"].to_list())

    only_master = sorted(in_master - on_disk)
    only_disk = sorted(on_disk - in_master)
    if only_master:
        print(f"  WARNING: {len(only_master)} master samples have no parquet: "
              f"{only_master[:5]}{' ...' if len(only_master) > 5 else ''}", file=sys.stderr)
    if only_disk:
        print(f"  WARNING: {len(only_disk)} parquets are not in the master and will be "
              f"skipped: {only_disk[:5]}{' ...' if len(only_disk) > 5 else ''}",
              file=sys.stderr)

    return (m.filter(pl.col("AtlasID").is_in(list(on_disk)))
             .select(have)
             .sort("AtlasID"))


# ----------------------------------------------------------------------------------------
# stage 2: long shards, one per sample
# ----------------------------------------------------------------------------------------

def _extract_one(job) -> tuple[str, str, int, float]:
    """Worker. Returns (AtlasID, status, rows, seconds)."""
    import shutil
    import polars as pl

    atlas_id, src, dest, keys_path, scratch, overwrite = job
    t0 = time.time()
    dest = Path(dest)
    if dest.exists() and not overwrite:
        return atlas_id, "skip", 0, 0.0
    src = Path(src)
    if not src.exists():
        return atlas_id, "missing input", 0, 0.0

    keys = pl.read_parquet(keys_path)  # anchor_id, BinID1, BinID2

    # Copy the input to local disk before reading it, then delete it.
    #
    # This looks like pointless extra work and is the single biggest win in the script. The
    # sample parquets live on an NFS mount, and reading one *in place* with scan_parquet
    # pulls roughly 4.6x the file's own size over the wire -- the aggregate link was
    # measured at ~108 MB/s while the run only converted ~23 MB/s of it into file bytes.
    # A sequential copy reads every byte exactly once. Measured on one 681 MB sample:
    # 50 s to copy, then 3.4 s to read and join locally, against 60-170 s to do it in place.
    # The work was never CPU-bound; it was bound by re-reading the same file over a network.
    local = None
    if scratch:
        # Named under a per-run subdirectory (see run_long). Two runs of this script
        # against the same scratch root would otherwise pick the same path for the same
        # sample, and the first to finish deletes the file the second is still reading --
        # which surfaces as a FileNotFoundError from inside a parquet scan, pointing at a
        # file the traceback says was just created.
        local = Path(scratch) / f"{atlas_id}_{RESOLUTION}.parquet"
        try:
            shutil.copyfile(src, local)   # os.sendfile on Linux
        except OSError as exc:
            # Out of scratch space, or a transient NFS error. Fall back to reading in
            # place: slower, but a run that finishes beats a run that dies at sample 700.
            if local.exists():
                local.unlink(missing_ok=True)
            local = None
            if not isinstance(exc, (FileNotFoundError, PermissionError)):
                pass

    try:
        df = (
            pl.scan_parquet(local or src)
              .select("BinID1", "BinID2", "RawCount", "BalancedCount", "KR_OE")
              .join(keys.lazy(), on=["BinID1", "BinID2"], how="inner")
              .select(
                  pl.col("anchor_id").cast(pl.Int32),
                  pl.col("RawCount").cast(pl.Float32),
                  pl.col("BalancedCount").cast(pl.Float32),
                  pl.col("KR_OE").cast(pl.Float32),
              )
              # Sorted so the wide stage's anchor_id range predicate maps onto contiguous
              # row groups instead of touching every one of them.
              .sort("anchor_id")
              .collect()
        )
    finally:
        if local is not None:
            local.unlink(missing_ok=True)

    tmp = dest.with_suffix(".parquet.tmp")
    df.write_parquet(tmp, compression="zstd", row_group_size=64_000,
                     statistics=True)
    tmp.replace(dest)
    return atlas_id, "ok", df.height, time.time() - t0


def run_long(args, samples: list[str], keys_path: Path, out_long: Path,
             scratch: Path | None) -> int:
    import multiprocessing as mp
    from concurrent.futures import ProcessPoolExecutor

    run_scratch = scratch / f"run_{os.getpid()}" if scratch else None
    if run_scratch is not None and not args.dry_run:
        run_scratch.mkdir(parents=True, exist_ok=True)

    jobs = [(s,
             str(args.samples_dir / f"{s}_{RESOLUTION}.parquet"),
             str(out_long / f"{s}.parquet"),
             str(keys_path),
             str(run_scratch) if run_scratch else "",
             args.overwrite)
            for s in samples]

    if args.dry_run:
        print(f"  would extract {len(jobs)} samples into {out_long}")
        return 0

    ok = skipped = failed = 0
    rows_total = 0
    started = time.time()
    n = len(jobs)

    # Each worker gets a small polars thread pool. Left at the default, six processes on a
    # 22-core host would each try to spin up 22 threads and spend the run contending.
    # Read by the worker at *import* time, which is why the pool below must spawn.
    os.environ["POLARS_MAX_THREADS"] = str(
        max(1, (os.cpu_count() or 8) // max(1, args.workers)))

    # spawn, not fork. The parent has already built the catalogue, so polars -- and the
    # rayon thread pool underneath it -- is live; forking a process with an active rayon
    # pool gives children a pool whose worker threads do not exist, and the first parallel
    # operation blocks forever. It presents as a run that produces no output and never
    # exits, with no error to point at.
    with ProcessPoolExecutor(max_workers=args.workers,
                             mp_context=mp.get_context("spawn")) as pool:
        for i, (atlas_id, status, rows, secs) in enumerate(
                pool.map(_extract_one, jobs, chunksize=1), start=1):
            if status == "ok":
                ok += 1
                rows_total += rows
                if i % 25 == 0 or i == n:
                    rate = i / max(1e-9, time.time() - started)
                    eta = (n - i) / max(1e-9, rate)
                    print(f"  [{i:>4}/{n}] {atlas_id} {rows:>8,} rows {secs:5.1f}s "
                          f"| eta {eta/60:4.1f} min")
            elif status == "skip":
                skipped += 1
            else:
                failed += 1
                print(f"  [{i:>4}/{n}] {atlas_id} !! {status}", file=sys.stderr)

    if run_scratch is not None:
        for leftover in run_scratch.glob("*.parquet"):
            leftover.unlink(missing_ok=True)
        try:
            run_scratch.rmdir()
        except OSError:
            pass

    print(f"\n  long: {ok} written, {skipped} skipped, {failed} failed | "
          f"{rows_total:,} rows in {(time.time()-started)/60:.1f} min")
    return failed


# ----------------------------------------------------------------------------------------
# stage 3: wide matrices, one per chromosome
# ----------------------------------------------------------------------------------------

def _pivot_one(job) -> tuple[str, str, int, int, float]:
    """Worker. Returns (chrom, status, n_rows, n_cols, seconds)."""
    import numpy as np
    import polars as pl

    chrom, lo, hi, samples, long_dir, dest, overwrite = job
    t0 = time.time()
    dest = Path(dest)
    if dest.exists() and not overwrite:
        return chrom, "skip", 0, 0, 0.0

    n_rows = hi - lo + 1
    long_dir = Path(long_dir)

    # NaN, not 0: an absent loop is an absent measurement. Filling a matrix of means with
    # zeros for unobserved pixels is the single easiest way to manufacture a difference
    # between two groups that differ only in sequencing depth.
    mat = np.full((n_rows, len(samples)), np.nan, dtype=np.float32)

    for j, sid in enumerate(samples):
        shard = long_dir / f"{sid}.parquet"
        if not shard.exists():
            return chrom, f"missing shard {sid}", 0, 0, 0.0
        df = (pl.scan_parquet(shard)
                .filter((pl.col("anchor_id") >= lo) & (pl.col("anchor_id") <= hi))
                .select("anchor_id", "KR_OE")
                .collect())
        if df.height:
            mat[df["anchor_id"].to_numpy() - lo, j] = df["KR_OE"].to_numpy()

    # NaN -> null on the way in. Polars treats the two as distinct for floats: null is
    # skipped by .mean()/.sum(), NaN propagates through them and turns any aggregate that
    # touches one into NaN. Parquet also stores a null as a definition bit with no value,
    # which matters when roughly half the matrix is absent. Verified safe because the source
    # parquets contain no NaN at all -- unmeasurable pixels are nulls there too -- so every
    # NaN here was put in by np.full above.
    out = pl.DataFrame({"anchor_id": np.arange(lo, hi + 1, dtype=np.int32)}).hstack(
        pl.from_numpy(mat, schema=list(samples)).with_columns(pl.all().fill_nan(None)))

    tmp = dest.with_suffix(".parquet.tmp")
    out.write_parquet(tmp, compression="zstd")
    tmp.replace(dest)
    return chrom, "ok", n_rows, len(samples), time.time() - t0


def run_wide(args, cat, samples: list[str], out_long: Path, out_wide: Path) -> int:
    import multiprocessing as mp
    import polars as pl
    from concurrent.futures import ProcessPoolExecutor

    chroms = [c.strip() for c in args.chromosomes.split(",") if c.strip()]
    spans = (cat.group_by("chrom1")
                .agg(pl.col("anchor_id").min().alias("lo"),
                     pl.col("anchor_id").max().alias("hi"),
                     pl.len().alias("n")))
    span = {r["chrom1"]: (r["lo"], r["hi"], r["n"]) for r in spans.iter_rows(named=True)}

    jobs = []
    for c in chroms:
        if c not in span:
            print(f"  {c}: not in the catalogue, skipped", file=sys.stderr)
            continue
        lo, hi, n = span[c]
        # Contiguity is what makes `anchor_id - lo` a valid row index. build_catalogue()
        # guarantees it; assert rather than trust, because a silently wrong offset would
        # scramble rows without producing an error anywhere.
        if hi - lo + 1 != n:
            raise SystemExit(f"{c}: anchor_id range {lo}-{hi} is not contiguous ({n} loops)")
        jobs.append((c, lo, hi, samples, str(out_long), str(out_wide / f"{c}.parquet"),
                     args.overwrite))

    if args.dry_run:
        for c, lo, hi, *_ in jobs:
            print(f"  would pivot {c}: {hi-lo+1:,} loops x {len(samples)} samples")
        return 0

    # Fewer workers than the long stage: each holds a full chr1-sized matrix (~262 MB) plus
    # read buffers, and the work is dominated by re-reading the shards rather than by CPU.
    workers = max(1, min(args.workers, 4))
    failed = 0
    started = time.time()
    with ProcessPoolExecutor(max_workers=workers,
                             mp_context=mp.get_context("spawn")) as pool:
        for chrom, status, n_rows, n_cols, secs in pool.map(_pivot_one, jobs, chunksize=1):
            if status == "ok":
                print(f"  {chrom:<6} {n_rows:>7,} loops x {n_cols} samples  {secs:6.1f}s")
            elif status == "skip":
                print(f"  {chrom:<6} exists, skipped")
            else:
                failed += 1
                print(f"  {chrom:<6} !! {status}", file=sys.stderr)
    print(f"\n  wide: {len(jobs)-failed} written in {(time.time()-started)/60:.1f} min")
    return failed


# ----------------------------------------------------------------------------------------
# stage 4: coverage report
# ----------------------------------------------------------------------------------------

def run_coverage(args, cat, samples: list[str], out_long: Path, out: Path) -> int:
    """coverage.tsv: per sample per chromosome, how many loops were hit and how many of
    those actually carry a KR_OE.

    This exists because of a case the master table does not record. SCA00003 and SCA00500
    both report n_failed_chroms = 0 and pass every QC column, yet every one of their ~6000
    chr22 loop pixels has a null KR_OE -- the pixels are there, the balancing is not. In the
    wide matrix that is an entire chromosome of one sample column silently empty, which
    reads as "this sample has no loops here" rather than "this sample was not balanced
    here". The two mean very different things for a group mean.

    So it is computed once and written down, rather than being rediscovered as a hole in
    someone's heatmap.
    """
    import polars as pl

    if args.dry_run:
        print(f"  would report coverage for {len(samples)} samples")
        return 0

    anchor_chrom = cat.select("anchor_id", pl.col("chrom1").alias("chrom"))
    rows = []
    for i, sid in enumerate(samples, start=1):
        shard = out_long / f"{sid}.parquet"
        if not shard.exists():
            print(f"  missing shard {sid}", file=sys.stderr)
            return 1
        rows.append(
            pl.read_parquet(shard, columns=["anchor_id", "KR_OE"])
              .join(anchor_chrom, on="anchor_id", how="left")
              .group_by("chrom")
              .agg(pl.len().alias("n_loops_hit"),
                   pl.col("KR_OE").is_not_null().sum().alias("n_kroe"))
              .with_columns(pl.lit(sid).alias("AtlasID"))
        )
        if i % 200 == 0:
            print(f"  [{i}/{len(samples)}]")

    cov = (pl.concat(rows)
             .with_columns((pl.col("n_kroe") / pl.col("n_loops_hit")).alias("frac_kroe"))
             .select("AtlasID", "chrom", "n_loops_hit", "n_kroe", "frac_kroe")
             .sort(["AtlasID", "chrom"]))
    cov.write_csv(out / "coverage.tsv", separator="\t")

    # A chromosome that was reached but never balanced. Not an error -- the extraction is
    # faithful to its input -- but the one thing about this matrix worth knowing up front.
    empty = cov.filter((pl.col("n_loops_hit") > 0) & (pl.col("n_kroe") == 0))
    n_loops_per_chrom = cat.group_by("chrom1").len()
    missing = (n_loops_per_chrom.join(
        cov.group_by("chrom").agg(pl.len().alias("n_samples")),
        left_on="chrom1", right_on="chrom", how="left")
        .filter(pl.col("n_samples").fill_null(0) < len(samples)))

    print(f"  wrote coverage.tsv ({cov.height:,} sample x chromosome rows)")
    if empty.height:
        s_aff = empty["AtlasID"].n_unique()
        print(f"\n  NOTE: {empty.height} sample x chromosome combinations have loop pixels "
              f"but no KR_OE at all\n        ({s_aff} samples affected). Those columns are "
              f"entirely null on that chromosome.")
        print(empty.group_by("chrom").agg(pl.len().alias("n_samples"))
                   .sort("n_samples", descending=True).head(8))
    if missing.height:
        print(f"\n  NOTE: {missing.height} chromosomes are absent from some samples entirely.")
    return 0


# ----------------------------------------------------------------------------------------

def main() -> int:
    args = parse_args()
    import polars as pl

    out = args.out
    out_long, out_wide = out / "long", out / "wide"
    cat_path, samples_path = out / "loops.parquet", out / "samples.tsv"
    keys_path = out / ".loop_keys.parquet"   # join keys only; an implementation detail

    for p in (args.loops, args.bins, args.master):
        if not p.exists():
            print(f"missing input: {p}", file=sys.stderr)
            return 1
    if not args.samples_dir.is_dir():
        print(f"samples dir is not a directory: {args.samples_dir}", file=sys.stderr)
        return 1

    # Local staging area for stage 1. Defaults beside the output, which is on local disk;
    # --scratch "" disables the copy and reads the inputs in place.
    scratch = None if args.scratch == "" else Path(args.scratch or (out / ".scratch"))
    if not args.dry_run:
        for d in (out, out_long, out_wide):
            d.mkdir(parents=True, exist_ok=True)
        if scratch is not None:
            scratch.mkdir(parents=True, exist_ok=True)

    print(f"loops      : {args.loops}")
    print(f"samples    : {args.samples_dir}")
    print(f"destination: {out}\n")

    # -- catalogue ------------------------------------------------------------------
    if args.stage in ("all", "catalogue") or not cat_path.exists():
        print("[catalogue]")
        cat = build_catalogue(args)
        smp = build_samples_table(args)
        print(f"  {cat.height:,} loops over {cat['chrom1'].n_unique()} chromosomes")
        print(f"  {smp.height:,} samples")
        if not args.dry_run:
            cat.write_parquet(cat_path, compression="zstd")
            smp.write_csv(samples_path, separator="\t")
            cat.select("anchor_id", "BinID1", "BinID2").write_parquet(keys_path)
            print(f"  wrote {cat_path.name}, {samples_path.name}")
    else:
        cat = pl.read_parquet(cat_path)
        smp = pl.read_csv(samples_path, separator="\t", infer_schema_length=5000)
        print(f"[catalogue] reusing {cat_path} ({cat.height:,} loops, {smp.height} samples)")
        if not keys_path.exists() and not args.dry_run:
            cat.select("anchor_id", "BinID1", "BinID2").write_parquet(keys_path)

    samples = smp["AtlasID"].to_list()

    # -- long ------------------------------------------------------------------------
    failed = 0
    if args.stage in ("all", "long"):
        subset = [s.strip() for s in args.samples.split(",") if s.strip()]
        todo = subset or samples
        unknown = sorted(set(todo) - set(samples))
        if unknown:
            print(f"unknown AtlasIDs requested: {unknown}", file=sys.stderr)
            return 1
        print(f"\n[long] {len(todo)} samples, {args.workers} workers")
        failed += run_long(args, todo, keys_path, out_long, scratch)

    # -- wide ------------------------------------------------------------------------
    if args.stage in ("all", "wide"):
        print(f"\n[wide] {len(samples)} columns")
        failed += run_wide(args, cat, samples, out_long, out_wide)

    # -- coverage --------------------------------------------------------------------
    if args.stage in ("all", "coverage"):
        print(f"\n[coverage]")
        failed += run_coverage(args, cat, samples, out_long, out)

    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
