#!/usr/bin/env python3
"""Fill the reference samples' own QC, and refresh the stale mcool columns.

Two independent gaps in the release-2 master, both fixed here because both are
"a derived column disagrees with what it describes", and both want the same
before/after diff.

1. The five reference samples had a null reference-QC block. They are the references —
   GM12878, IMR-90, RPE-1, PrimNeuron and H9, matching the five gw_avg_corr_* columns —
   so there was nothing to correlate them against, and the pipeline left the row empty.
   Empty is the wrong answer: a sample compared against itself correlates perfectly, and a
   null reads as "unknown" to anything filtering on QC. Each now names itself in best_ref,
   scores 1.0 against itself, and passes.

2. Normalizations_MCOOL and Resolutions_MCOOL still describe the .hic inputs of the 73
   reharmonised samples rather than the mcools that exist — the same 12-hour staleness
   that MasterTable_mcool_fileAttr.tsv had before it was rebuilt from the files. They are
   refreshed from that table, which is now read back out of the files themselves
   (scripts/utils/build_mcool_fileattr.py).

Writes a new master and keeps the old one beside it. --dry-run prints the diff only.

    python3 scripts/utils/fix_master_reference_qc.py --dry-run
    python3 scripts/utils/fix_master_reference_qc.py
"""
import argparse
import shutil
from datetime import date
from pathlib import Path

import polars as pl

ROOT = Path(__file__).resolve().parents[2]
MASTER = ROOT / "data/release2/metadata/master/MasterTable_full_metadata.csv"
FILEATT = ROOT / "data/release2/metadata/master/file_info/MasterTable_mcool_fileAttr.tsv"

# Which reference each of the five IS. Keyed by AtlasID rather than matched on the name in
# AtlasEntry: the entry text is curated prose and could be reworded, while these five rows
# are a fixed fact about release 2.
SELF_REFERENCE = {
    "SCA00212": "IMR-90",
    "SCA00369": "RPE-1",
    "SCA00437": "H9",
    "SCA00774": "GM12878",
    "SCA00969": "PrimNeuron",
}


def fill_reference_rows(m: pl.DataFrame) -> pl.DataFrame:
    ids = list(SELF_REFERENCE)
    is_ref = pl.col("AtlasID").is_in(ids)
    ref_of = pl.col("AtlasID").replace_strict(SELF_REFERENCE, default=None)

    m = m.with_columns(
        pl.when(is_ref).then(ref_of).otherwise(pl.col("best_ref")).alias("best_ref"),
        pl.when(is_ref).then(pl.lit(1.0)).otherwise(pl.col("best_corr")).alias("best_corr"),
        pl.when(is_ref).then(pl.lit(0, dtype=pl.Int64))
          .otherwise(pl.col("n_failed_chroms")).alias("n_failed_chroms"),
        pl.when(is_ref).then(pl.lit("pass")).otherwise(pl.col("chrom_ref_qc")).alias("chrom_ref_qc"),
        pl.when(is_ref).then(pl.lit("pass")).otherwise(pl.col("calder_qc")).alias("calder_qc"),
    )

    # A reference correlates 1.0 with itself, and is left as-is against the other four —
    # those values are real measurements between two different references.
    for atlas_id, ref in SELF_REFERENCE.items():
        col = f"gw_avg_corr_{ref}"
        if col in m.columns:
            m = m.with_columns(
                pl.when(pl.col("AtlasID") == atlas_id).then(pl.lit(1.0))
                  .otherwise(pl.col(col)).alias(col)
            )
    return m


def refresh_mcool_columns(m: pl.DataFrame, att: pl.DataFrame) -> pl.DataFrame:
    # The master spells these lists with ';' and the file table with ','. Keep the
    # master's spelling — anything already parsing it splits on ';'.
    fresh = att.select(
        "AtlasID",
        pl.col("Normalizations").str.replace_all(",", ";").alias("_norm"),
        pl.col("AvailableResolutions").str.replace_all(",", ";").alias("_res"),
    )
    return (
        m.join(fresh, on="AtlasID", how="left")
        .with_columns(
            pl.coalesce("_norm", "Normalizations_MCOOL").alias("Normalizations_MCOOL"),
            pl.coalesce("_res", "Resolutions_MCOOL").alias("Resolutions_MCOOL"),
        )
        .drop("_norm", "_res")
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--master", type=Path, default=MASTER)
    ap.add_argument("--file-attr", type=Path, default=FILEATT)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    before = pl.read_csv(args.master, infer_schema_length=5000)
    att = pl.read_csv(args.file_attr, separator="\t", infer_schema_length=5000)

    after = refresh_mcool_columns(fill_reference_rows(before), att)
    # Column order is part of the file's contract; the joins must not reorder it.
    after = after.select(before.columns)

    print(f"master   {args.master}  ({before.height} rows)\n")
    print("reference rows filled:")
    cols = ["AtlasID", "best_ref", "best_corr", "n_failed_chroms", "chrom_ref_qc", "calder_qc"]
    print(after.filter(pl.col("AtlasID").is_in(list(SELF_REFERENCE)))
               .select(cols).to_pandas().to_string(index=False))

    for col in ("Normalizations_MCOOL", "Resolutions_MCOOL"):
        changed = before.select("AtlasID", col).join(
            after.select("AtlasID", pl.col(col).alias("new")), on="AtlasID"
        ).filter(pl.col(col) != pl.col("new"))
        print(f"\n{col}: {changed.height} rows refreshed")
        if changed.height:
            r = changed.row(0, named=True)
            print(f"  e.g. {r['AtlasID']}\n    was: {r[col][:80]}\n    now: {r['new'][:80]}")

    nulls = {c: after[c].null_count() for c in
             ("best_ref", "best_corr", "n_failed_chroms", "chrom_ref_qc", "calder_qc")}
    print(f"\nnulls after: {nulls}")

    if args.dry_run:
        print("\n(dry run — nothing written)")
        return

    backup = args.master.with_suffix(f".pre_refqc_{date.today():%Y%m%d}.csv")
    shutil.copy2(args.master, backup)
    after.write_csv(args.master)
    print(f"\nwrote {args.master}\nkept  {backup}")


main()
