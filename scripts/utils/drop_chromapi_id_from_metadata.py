#!/usr/bin/env python3
"""Remove ChromAPI_ID from the shipped release-2 metadata.

ChromAPI_ID is a backend addressing detail, not curated metadata. It decides which
parquet shard a sample's contacts live in (`ChromAPI_ID // group_size`), it is assigned
by the build, and no human should be setting it. Its authority is
lookup_tables/AtlasID_to_chromAPI.json, and chromapi now derives the column from that map
at load (state._derive_chromapi_ids).

Carrying a second copy in the master was not merely redundant — it was actively wrong.
The release-2 master shipped a sequential 0..1041 numbering while the shards use the
lineage-ordered 0..4400, and because the two ranges overlap, the metadata join matched
the wrong row instead of failing: four samples requested, three came back under other
samples' names. A column that duplicates the map is a column that can disagree with it,
and nothing downstream can tell.

Touches only the files the platform reads. The working files under
metadata/release2_meta/, curation/ and backup*/ keep the column: they are the record of
how the master was built, and rewriting them would erase that.

    python3 scripts/utils/drop_chromapi_id_from_metadata.py --dry-run
    python3 scripts/utils/drop_chromapi_id_from_metadata.py
"""
import argparse
import shutil
from datetime import date
from pathlib import Path

import polars as pl

ROOT = Path(__file__).resolve().parents[2]
COLUMN = "ChromAPI_ID"

# (path, separator). The parquet twin is rewritten from the csv so the two cannot drift.
TARGETS = [
    (ROOT / "data/release2/metadata/master/MasterTable_full_metadata.csv", ","),
    (ROOT / "data/release2/metadata/master/MasterTable_full_metadata.tsv", "\t"),
    # Appended to by an approved submission; models/submission.CURATION_COLUMNS is its
    # positional layout and drops the column in the same change.
    (ROOT / "data/hv_metadata/MasterTable_curation_r2_revPending.csv", ","),
]
PARQUET = ROOT / "data/release2/metadata/master/MasterTable_full_metadata.parquet"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    stamp = f"{date.today():%Y%m%d}"

    for path, sep in TARGETS:
        if not path.exists():
            print(f"  MISSING  {path}")
            continue
        df = pl.read_csv(path, separator=sep, infer_schema_length=5000)
        if COLUMN not in df.columns:
            print(f"  already clean  {path.name} ({df.width} cols)")
            continue
        out = df.drop(COLUMN)
        print(f"  {path.name}: {df.width} -> {out.width} columns, {out.height} rows")
        if args.dry_run:
            continue
        shutil.copy2(path, path.with_suffix(f".pre_dropid_{stamp}{path.suffix}"))
        out.write_csv(path, separator=sep)

    if PARQUET.exists():
        df = pl.read_parquet(PARQUET)
        if COLUMN in df.columns:
            print(f"  {PARQUET.name}: {df.width} -> {df.width - 1} columns")
            if not args.dry_run:
                shutil.copy2(PARQUET, PARQUET.with_suffix(f".pre_dropid_{stamp}.parquet"))
                df.drop(COLUMN).write_parquet(PARQUET)
        else:
            print(f"  already clean  {PARQUET.name}")

    print("\n(dry run — nothing written)" if args.dry_run else "\ndone; originals kept as .pre_dropid_*")


main()
