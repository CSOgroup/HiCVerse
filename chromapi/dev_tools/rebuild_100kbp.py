"""
Convert old 100kb sample/chrom parquet layout into grouped ChromAPI layout.

Old:
100kbp/
  SCA00001/
    chr1.parquet
    chr2.parquet
    ...

New:
100kbp_grouped/
  chr1/
    group_000.parquet
    group_001.parquet
"""

import os
import gc
import glob
import json
import time
import argparse
from pathlib import Path

import polars as pl
import pyarrow.parquet as pq


def args_parser():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--chromosomes",
        type=str,
        default=",".join([f"chr{i}" for i in range(1, 23)] + ["chrX"]),
    )
    parser.add_argument("--group-size", type=int, default=50)
    parser.add_argument("--overwrite", action="store_true")
    return parser


args = args_parser().parse_args()

CHROMS = [c.strip() for c in args.chromosomes.split(",") if c.strip()]
GROUP_SIZE = args.group_size

ROW_GROUP_SIZE = 1_000_000
COMPRESSION = "zstd"

OLD_100KBP = Path("/mnt/ndata/karol/hicVerse/data/atlas_parquet/cis/100kbp")
NEW_100KBP = Path("/mnt/ndata/karol/hicVerse/data/parquet_database/100kbp")

SAMPLE_TO_ID_FILE = Path(
    "/mnt/ndata/karol/hicVerse/data/parquet_database/lookup_tables/AtlasID_to_chromAPI.json"
)

NEEDED_OLD_COLUMNS = [
    "BinID1",
    "BinID2",
    "RawCount",
    "BalancedCount",
    "OE",
    "distance",
]

FINAL_COLUMNS = [
    "BinID1",
    "BinID2",
    "dist",
    "band_id",
    "band_bucket",
    "RawCount",
    "BalancedCount",
    "KR_OE",
    "ChromAPI_ID",
]

SORT_COLUMNS = ["BinID1", "BinID2", "ChromAPI_ID"]


def chunked(items, size):
    for i in range(0, len(items), size):
        yield items[i:i + size]


def load_sample_mapping() -> dict[str, int]:
    with open(SAMPLE_TO_ID_FILE) as f:
        raw = json.load(f)
    return {str(k): int(v) for k, v in raw.items()}


def convert_one_sample_chrom(sample: str, chrom: str, chromapi_id: int) -> pl.DataFrame:
    path = OLD_100KBP / sample / f"{chrom}.parquet"

    if not path.exists():
        return pl.DataFrame(schema={c: pl.Int32 for c in FINAL_COLUMNS})

    df = (
        pl.scan_parquet(str(path))
        .select(NEEDED_OLD_COLUMNS)
        .rename({
            "distance": "dist",
            "OE": "KR_OE",
        })
        .with_columns([
            pl.col("BinID1").cast(pl.Int32),
            pl.col("BinID2").cast(pl.Int32),
            pl.col("dist").cast(pl.Int32),

            # same convention as 10kbp layout
            (pl.col("dist") // 10).cast(pl.Int32).alias("band_id"),
            (pl.col("dist") // 100).cast(pl.Int32).alias("band_bucket"),

            pl.col("RawCount").cast(pl.Int32),
            pl.col("BalancedCount").cast(pl.Float32),
            pl.col("KR_OE").cast(pl.Float32),

            pl.lit(chromapi_id).cast(pl.Int32).alias("ChromAPI_ID"),
        ])
        .select(FINAL_COLUMNS)
        .collect()
    )

    return df


def write_group_chrom(sample_group: list[str], chrom: str, out_path: Path, sample_to_id: dict[str, int]):
    writer = None
    schema = None

    written_samples = 0
    written_rows = 0
    t0 = time.time()
    i=0
    try:
        for i, sample in enumerate(sample_group, start=1):
            if sample not in sample_to_id:
                print(f"⚠️ Missing ChromAPI_ID for {sample}; skipping")
                continue
            if i % 100 == 0:
                print(f"[{chrom}] processing sample {i}/{len(sample_group)}: {sample} | written_samples={written_samples} written_rows={written_rows:,}")

            chromapi_id = sample_to_id[sample]
            df = convert_one_sample_chrom(sample, chrom, chromapi_id)

            if df.is_empty():
                continue

            df = df.sort(SORT_COLUMNS)
            table = df.to_arrow()

            if writer is None:
                writer = pq.ParquetWriter(
                    str(out_path),
                    table.schema,
                    compression=COMPRESSION,
                )
                schema = table.schema
            elif table.schema != schema:
                table = table.cast(schema)

            writer.write_table(table, row_group_size=ROW_GROUP_SIZE)

            written_samples += 1
            written_rows += df.height

            del df
            del table
            gc.collect()

        dt = time.time() - t0
        print(
            f"✅ Written {out_path} | "
            f"samples={written_samples} rows={written_rows:,} time={dt:.1f}s"
        )

    finally:
        if writer is not None:
            writer.close()


def main():
    print("Converting old 100kbp layout to grouped ChromAPI layout")
    print(f"Old path: {OLD_100KBP}")
    print(f"New path: {NEW_100KBP}")
    print(f"Chromosomes: {CHROMS}")
    print(f"Group size: {GROUP_SIZE}")

    sample_to_id = load_sample_mapping()

    sample_dirs = sorted(
        p.name for p in OLD_100KBP.iterdir()
        if p.is_dir()
    )

    print(f"Found {len(sample_dirs)} sample directories")

    NEW_100KBP.mkdir(parents=True, exist_ok=True)

    for chrom in CHROMS:
        chrom_dir = NEW_100KBP / chrom
        chrom_dir.mkdir(parents=True, exist_ok=True)

        for group_idx, sample_group in enumerate(chunked(sample_dirs, GROUP_SIZE)):
            out_path = chrom_dir / f"group_{group_idx:03d}.parquet"

            if out_path.exists() and not args.overwrite:
                print(f"⏭️ Skipping existing file: {out_path}")
                continue

            if out_path.exists() and args.overwrite:
                out_path.unlink()

            write_group_chrom(sample_group, chrom, out_path, sample_to_id)


if __name__ == "__main__":
    main()
