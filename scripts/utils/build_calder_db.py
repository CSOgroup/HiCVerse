#!/usr/bin/env python3
"""Repack the Calder pipeline output into the layout chromAPI serves.

The pipeline writes one parquet per sample per chromosome:

    subcomp_pq/{AtlasID}/{resolution}/{chrom}.parquet

which is the right shape for producing the data and the wrong shape for serving it:
answering "rank across this group over this chromosome" would mean opening one file per
sample. The API reads the transpose — one file per chromosome holding every sample, with
AtlasID as a column:

    {out}/{resolution}/{chrom}.parquet

That is what services/subcomp.py:_chrom_path() builds, and this script produces it.

Columns are reduced to the five the serving code actually reads. Everything downstream
goes through _scan_ranks() or aggregate_rank_profile(), and /compartments/region returns
AtlasID/chrom/start/end/Rank — the genome browser derives its A.1.1-B.2.2 colours from
Rank client-side. `8subcomp` holds the actual Calder call and would let the browser stop
inferring it; carrying it through is a worthwhile change but a different one.

Rank is written as Float64 at BOTH resolutions. Release 1 stored it as Float64 at 10kbp
and as a *string* at 50kbp, which is not a cosmetic difference: .mean() over strings
cannot be computed, so every 50kbp rank profile came back empty and the endpoint answered
404 "no subcompartment data" as though the samples had no coverage. _scan_ranks() casts on
read to paper over it. That cast stays as a safety net, but data written by this script
should never need it.

Usage:
    python3 scripts/utils/build_calder_db.py \\
        --src  data/release2/subcomp_nf_processed_5ref/subcomp_pq \\
        --out  data/release2/db_calder
"""
from __future__ import annotations

import argparse
import shutil
import sys
import time
from pathlib import Path

import polars as pl

RESOLUTIONS = ("10kbp", "50kbp")
CHROMS = [f"chr{i}" for i in range(1, 23)] + ["chrX"]

# The five columns chromAPI reads, in the order release 1 wrote them.
OUT_COLUMNS = ["AtlasID", "chrom", "start", "end", "Rank"]


def args_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--src", required=True, type=Path,
                   help="subcomp_pq directory holding one folder per AtlasID")
    p.add_argument("--out", required=True, type=Path,
                   help="destination root; {resolution}/{chrom}.parquet is written under it")
    p.add_argument("--resolutions", default=",".join(RESOLUTIONS),
                   help="comma-separated subset, for a partial rebuild")
    p.add_argument("--chromosomes", default=",".join(CHROMS),
                   help="comma-separated subset, for a partial rebuild")
    p.add_argument("--overwrite", action="store_true",
                   help="rewrite outputs that already exist (default: skip them)")
    p.add_argument("--dry-run", action="store_true",
                   help="report what would be built, write nothing")
    return p


def build_one(src: Path, out: Path, resolution: str, chrom: str,
              *, overwrite: bool, dry_run: bool) -> tuple[str, int, int]:
    """Write {out}/{resolution}/{chrom}.parquet. Returns (status, rows, samples)."""
    dest = out / resolution / f"{chrom}.parquet"
    if dest.exists() and not overwrite:
        return "skip", 0, 0

    # One glob rather than 1040 separate reads: the sample id is a path component, and it
    # is already a column in every source file, so nothing has to be recovered from the
    # path itself.
    pattern = str(src / "*" / resolution / f"{chrom}.parquet")

    lf = pl.scan_parquet(pattern)
    try:
        available = lf.collect_schema().names()
    except Exception as exc:                     # no file matched the glob
        return f"missing ({type(exc).__name__})", 0, 0

    missing = {"AtlasID", "chr", "start", "end", "comp_rank"} - set(available)
    if missing:
        return f"bad schema, missing {sorted(missing)}", 0, 0

    df = (
        lf.select(
            pl.col("AtlasID").cast(pl.Utf8),
            pl.col("chr").cast(pl.Utf8).alias("chrom"),
            pl.col("start").cast(pl.Int64),
            pl.col("end").cast(pl.Int64),
            # strict=False so an unparseable value becomes null rather than aborting the
            # whole chromosome. A null rank is already handled everywhere downstream — it
            # breaks the line rather than reading as zero.
            pl.col("comp_rank").cast(pl.Float64, strict=False).alias("Rank"),
        )
        # Sorted so range queries on a chromosome read contiguously, and so two runs of
        # this script over the same input produce byte-comparable output.
        .sort(["AtlasID", "start"])
        .collect()
    )

    if df.is_empty():
        return "empty", 0, 0

    n_samples = df["AtlasID"].n_unique()
    if dry_run:
        return "dry-run", df.height, n_samples

    dest.parent.mkdir(parents=True, exist_ok=True)
    # Write beside the target and move into place, so an interrupted run cannot leave a
    # half-written file that looks complete to the API.
    tmp = dest.with_suffix(".parquet.tmp")
    df.select(OUT_COLUMNS).write_parquet(tmp, compression="zstd")
    tmp.replace(dest)
    return "ok", df.height, n_samples


def main() -> int:
    args = args_parser().parse_args()
    resolutions = [r.strip() for r in args.resolutions.split(",") if r.strip()]
    chroms = [c.strip() for c in args.chromosomes.split(",") if c.strip()]

    if not args.src.is_dir():
        print(f"src is not a directory: {args.src}", file=sys.stderr)
        return 1

    n_samples_on_disk = sum(1 for p in args.src.iterdir() if p.is_dir())
    print(f"source     : {args.src}  ({n_samples_on_disk} sample directories)")
    print(f"destination: {args.out}")
    print(f"building   : {len(resolutions)} x {len(chroms)} = "
          f"{len(resolutions) * len(chroms)} files\n")

    started = time.time()
    totals = {"ok": 0, "skip": 0, "other": 0}
    rows_total = 0
    sample_counts: set[int] = set()

    for resolution in resolutions:
        for chrom in chroms:
            t0 = time.time()
            status, rows, samples = build_one(
                args.src, args.out, resolution, chrom,
                overwrite=args.overwrite, dry_run=args.dry_run)
            if status in ("ok", "dry-run"):
                totals["ok"] += 1
                rows_total += rows
                sample_counts.add(samples)
                print(f"  {resolution:>6} {chrom:<6} {rows:>10,} rows  "
                      f"{samples:>5} samples  {time.time()-t0:5.1f}s")
            elif status == "skip":
                totals["skip"] += 1
                print(f"  {resolution:>6} {chrom:<6} exists, skipped")
            else:
                totals["other"] += 1
                print(f"  {resolution:>6} {chrom:<6} !! {status}")

    print(f"\nbuilt {totals['ok']}, skipped {totals['skip']}, failed {totals['other']}")
    print(f"rows {rows_total:,} in {time.time()-started:.0f}s")

    # Every chromosome should carry the same sample count. A file short of the others
    # means that chromosome dropped samples somewhere in the pipeline, and it is far
    # cheaper to notice here than as a gap in a rank profile later.
    if len(sample_counts) > 1:
        print(f"\nWARNING: sample count differs between outputs: {sorted(sample_counts)}",
              file=sys.stderr)
        return 2
    if sample_counts and n_samples_on_disk not in sample_counts:
        print(f"\nWARNING: {n_samples_on_disk} sample directories but "
              f"{sample_counts.pop()} distinct AtlasIDs in the output", file=sys.stderr)
        return 2
    return 0 if totals["other"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
