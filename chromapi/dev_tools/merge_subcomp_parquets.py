"""
Merge per-sample Calder subcompartment parquets into one file per chrom×resolution.

Current layout (slow for multi-sample queries):
  {SUB_PQ}/{resolution}/{AtlasID}/{chrom}.parquet   — N files opened per query

Target layout (single file open regardless of sample count):
  {OUT_DIR}/{resolution}/{chrom}.parquet             — filter by AtlasID column

Row groups are sorted by (AtlasID, start) so Polars' predicate pushdown can skip
groups that don't match the requested sample set.

Usage
-----
# dry-run — just print what would be written
python merge_subcomp_parquets.py --dry-run

# run with defaults (SUB_PQ from env, writes to SUB_PQ/../parquet_calder_flat)
DATA_ROOT=/data python merge_subcomp_parquets.py

# explicit paths
python merge_subcomp_parquets.py \
    --src  /data/parquet_calder \
    --out  /data/parquet_calder_flat \
    --resolutions 10kbp,50kbp,100kbp \
    --overwrite

After running, update SUB_PQ in config.py to point at the new directory,
and simplify services/subcomp.py (see bottom of this file for the new version).
"""

import argparse
import gc
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import polars as pl
import pyarrow.parquet as pq


# ── Config ────────────────────────────────────────────────────────────────────

CHROMOSOMES = [f"chr{i}" for i in range(1, 23)] + ["chrX", "chrY"]
RESOLUTIONS = ["10kbp", "50kbp", "100kbp"]

# One row group per ~2 samples at typical chr size.
# Keeping this small (relative to N_samples × bins_per_chr) means Polars can
# skip most row groups when filtering by a small sample set.
ROW_GROUP_SIZE = 10_000
COMPRESSION    = "zstd"


# ── CLI ───────────────────────────────────────────────────────────────────────

def parse_args():
    data_root = os.environ.get("DATA_ROOT", "")
    default_src = str(Path(data_root) / "parquet_calder") if data_root else ""
    default_out = str(Path(data_root) / "parquet_calder_flat") if data_root else ""

    p = argparse.ArgumentParser(description="Merge per-sample Calder parquets into per-chrom files")
    p.add_argument("--src",  default=default_src,
                   help="Root of current per-sample layout  [%(default)s]")
    p.add_argument("--out",  default=default_out,
                   help="Root for new per-chrom layout       [%(default)s]")
    p.add_argument("--resolutions", default=",".join(RESOLUTIONS),
                   help="Comma-separated resolutions          [%(default)s]")
    p.add_argument("--chromosomes", default=",".join(CHROMOSOMES),
                   help="Comma-separated chromosomes          [%(default)s]")
    p.add_argument("--overwrite", action="store_true",
                   help="Re-write files that already exist")
    p.add_argument("--dry-run", action="store_true",
                   help="Print plan without writing anything")
    p.add_argument("--workers", type=int, default=os.cpu_count(),
                   help="Parallel worker processes (default: all cores)")
    return p.parse_args()


# ── Core ──────────────────────────────────────────────────────────────────────

def discover_samples(res_dir: Path) -> list[str]:
    """Return sorted list of AtlasID directory names present under res_dir."""
    return sorted(p.name for p in res_dir.iterdir() if p.is_dir())


def merge_chrom(
    res_dir:   Path,
    samples:   list[str],
    chrom:     str,
    out_path:  Path,
    dry_run:   bool = False,
) -> tuple[int, int]:
    """
    Read {res_dir}/{sample}/{chrom}.parquet for every sample,
    add an AtlasID column, sort by (AtlasID, start), and write to out_path.

    Returns (n_samples_written, n_rows_written).
    """
    if dry_run:
        present = sum(1 for s in samples if (res_dir / s / f"{chrom}.parquet").exists())
        print(f"  [dry-run] {out_path}  ({present}/{len(samples)} samples have {chrom})")
        return 0, 0

    writer       = None
    schema       = None
    n_samples    = 0
    n_rows       = 0
    t0           = time.time()

    for i, sample in enumerate(samples, 1):
        src = res_dir / sample / f"{chrom}.parquet"
        if not src.exists():
            continue

        try:
            df = (
                pl.scan_parquet(str(src))
                .with_columns(pl.lit(sample).alias("AtlasID"))
                .collect()
            )
        except Exception as exc:
            print(f"  WARNING: failed to read {src}: {exc}", file=sys.stderr)
            continue

        if df.is_empty():
            continue

        # Ensure AtlasID is first column, sorted so row-group stats help predicate pushdown
        cols = ["AtlasID"] + [c for c in df.columns if c != "AtlasID"]
        df   = df.select(cols).sort(["AtlasID", "start"])

        table = df.to_arrow()

        if writer is None:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            writer = pq.ParquetWriter(str(out_path), table.schema, compression=COMPRESSION)
            schema = table.schema
        elif table.schema != schema:
            try:
                table = table.cast(schema)
            except Exception as exc:
                print(f"  WARNING: schema mismatch for {sample}/{chrom}, skipping: {exc}",
                      file=sys.stderr)
                del df, table
                gc.collect()
                continue

        writer.write_table(table, row_group_size=ROW_GROUP_SIZE)
        n_samples += 1
        n_rows    += df.height

        del df, table
        gc.collect()

        if i % 100 == 0:
            print(f"  [{chrom}] {i}/{len(samples)} samples scanned, "
                  f"{n_samples} written, {n_rows:,} rows …")

    if writer is not None:
        writer.close()

    dt = time.time() - t0
    size_mb = out_path.stat().st_size / 1_048_576 if out_path.exists() else 0
    print(f"  ✓ {out_path.name}  samples={n_samples}  rows={n_rows:,}  "
          f"size={size_mb:.1f} MB  time={dt:.1f}s")
    return n_samples, n_rows


# ── Parallel worker (must be top-level for pickling) ─────────────────────────

def _worker(args_tuple):
    res_dir, samples, chrom, out_path, overwrite, dry_run = args_tuple
    if out_path.exists() and not overwrite:
        return chrom, 0, 0, "skip"
    if out_path.exists() and overwrite and not dry_run:
        out_path.unlink()
    ns, nr = merge_chrom(res_dir, samples, chrom, out_path, dry_run=dry_run)
    return chrom, ns, nr, "ok"


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    args = parse_args()

    if not args.src:
        print("ERROR: --src is required (or set DATA_ROOT env var)", file=sys.stderr)
        sys.exit(1)
    if not args.out:
        print("ERROR: --out is required (or set DATA_ROOT env var)", file=sys.stderr)
        sys.exit(1)

    src_root = Path(args.src)
    out_root = Path(args.out)
    resolutions = [r.strip() for r in args.resolutions.split(",") if r.strip()]
    chromosomes = [c.strip() for c in args.chromosomes.split(",") if c.strip()]

    workers = max(1, args.workers)
    print("=" * 60)
    print("merge_subcomp_parquets.py")
    print(f"  src         : {src_root}")
    print(f"  out         : {out_root}")
    print(f"  resolutions : {resolutions}")
    print(f"  chromosomes : {chromosomes}")
    print(f"  row_group   : {ROW_GROUP_SIZE:,}")
    print(f"  compression : {COMPRESSION}")
    print(f"  overwrite   : {args.overwrite}")
    print(f"  dry-run     : {args.dry_run}")
    print(f"  workers     : {workers}")
    print("=" * 60)

    total_samples = 0
    total_rows    = 0

    for res in resolutions:
        res_src = src_root / res
        res_out = out_root / res

        if not res_src.exists():
            print(f"\n[{res}] source directory not found, skipping: {res_src}")
            continue

        samples = discover_samples(res_src)
        print(f"\n[{res}] {len(samples)} sample directories found — dispatching {len(chromosomes)} chroms across {workers} workers")

        if not args.dry_run:
            res_out.mkdir(parents=True, exist_ok=True)

        jobs = [
            (res_src, samples, chrom, res_out / f"{chrom}.parquet", args.overwrite, args.dry_run)
            for chrom in chromosomes
        ]

        if workers == 1 or args.dry_run:
            for job in jobs:
                chrom, ns, nr, status = _worker(job)
                if status == "skip":
                    print(f"  ⏭  {chrom}.parquet already exists, skipping")
                total_samples += ns
                total_rows    += nr
        else:
            futures = {}
            with ProcessPoolExecutor(max_workers=workers) as pool:
                for job in jobs:
                    f = pool.submit(_worker, job)
                    futures[f] = job[2]  # chrom name
                for f in as_completed(futures):
                    chrom, ns, nr, status = f.result()
                    if status == "skip":
                        print(f"  ⏭  {chrom}.parquet already exists, skipping")
                    total_samples += ns
                    total_rows    += nr

    print("\n" + "=" * 60)
    if args.dry_run:
        print("Dry-run complete — nothing written.")
    else:
        print(f"Done.  total rows written: {total_rows:,}")
        print(f"\nNext steps:")
        print(f"  1. Verify a sample file:  python -c \"")
        print(f"       import polars as pl")
        print(f"       df = pl.read_parquet('{out_root}/50kbp/chr6.parquet')")
        print(f"       print(df.shape, df.columns, df['AtlasID'].n_unique(), 'samples')\"")
        print(f"  2. Update config.py:  SUB_PQ = '{out_root}'")
        print(f"  3. Update services/subcomp.py — see comment below for new _get_files() replacement")
    print("=" * 60)


if __name__ == "__main__":
    main()


# ── services/subcomp.py replacement (paste after migration) ──────────────────
#
# Replace _get_files + fetch_subcomp_long + fetch_subcomp_chrom with:
#
#   def _chrom_path(resolution: str, chrom: str) -> Path:
#       return Path(SUB_PQ) / resolution / f"{chrom}.parquet"
#
#   def fetch_subcomp_long(samples, chrom, start, end, resolution="50kbp"):
#       path = _chrom_path(resolution, chrom)
#       if not path.exists():
#           return pl.DataFrame()
#       return (
#           pl.scan_parquet(str(path))
#           .filter(pl.col("AtlasID").is_in(samples))
#           .filter((pl.col("start") <= end) & (pl.col("end") >= start))
#           .collect(engine="streaming")
#       )
#
#   def fetch_subcomp_chrom(samples, chrom, resolution="50kbp"):
#       path = _chrom_path(resolution, chrom)
#       if not path.exists():
#           return pl.DataFrame()
#       return (
#           pl.scan_parquet(str(path))
#           .filter(pl.col("AtlasID").is_in(samples))
#           .collect(engine="streaming")
#       )
#
#   def available_subcomp_samples(resolution: str = "50kbp") -> set[str]:
#       base = Path(SUB_PQ) / resolution
#       if not base.exists():
#           return set()
#       # read AtlasID column from one small file to get the sample list
#       files = sorted(base.glob("chr*.parquet"))
#       if not files:
#           return set()
#       return set(pl.scan_parquet(str(files[0])).select("AtlasID")
#                    .collect()["AtlasID"].to_list())
