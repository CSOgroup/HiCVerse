#!/usr/bin/env python3
"""Build the domains table behind POST /api/v1/exports/regions: every map's native domains in one Parquet.

Stacks, for every map, its CALDER sub-compartment domains (8-level label) and its consensus TADs (round 1)
into one table sorted by chromosome and start, so a region query reads only the row groups of its
chromosomes:

    AtlasID  kind ("calder" | "tad")  chrom  start  end  label (CALDER 8-level label; null for TADs)

Coordinates are 0-based, half-open, Int32. Inputs, per map:
    <calder_dir>/<AtlasID>_domains.bed.gz   tab-separated, header: chr start end 8subcomp ... (0-based)
    <tad_dir>/<AtlasID>.tsv.gz               tab-separated, header: chr start end ... round (starts 1-based)

usage: build_domains_table.py --calder-dir DIR --tad-dir DIR --out domains.parquet [--workers 8]
"""
import argparse
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import polars as pl

CHROMS = [f"chr{i}" for i in range(1, 23)] + ["chrX"]
LEVELS = ["A.1.1", "A.1.2", "A.2.1", "A.2.2", "B.1.1", "B.1.2", "B.2.1", "B.2.2"]


def read_calder(path: Path, aid: str) -> pl.DataFrame:
    df = pl.read_csv(path, separator="\t", columns=["chr", "start", "end", "8subcomp"],
                     schema_overrides={"chr": pl.Utf8, "start": pl.Int64, "end": pl.Int64, "8subcomp": pl.Utf8})
    return df.select(pl.lit(aid).alias("AtlasID"), pl.lit("calder").alias("kind"), pl.col("chr").alias("chrom"),
                     "start", "end", pl.col("8subcomp").alias("label"))


def read_tads(path: Path, aid: str) -> pl.DataFrame:
    df = pl.read_csv(path, separator="\t", quote_char=None, columns=["chr", "start", "end", "round"],
                     schema_overrides={"chr": pl.Utf8, "start": pl.Int64, "end": pl.Int64, "round": pl.Int64})
    return df.filter(pl.col("round") == 1).select(                       # 1-based starts -> 0-based
        pl.lit(aid).alias("AtlasID"), pl.lit("tad").alias("kind"), pl.col("chr").alias("chrom"),
        (pl.col("start") - 1).alias("start"), "end", pl.lit(None, pl.Utf8).alias("label"))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--calder-dir", required=True, type=Path)
    ap.add_argument("--tad-dir", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--workers", type=int, default=8)
    a = ap.parse_args(argv)

    cal = {p.name.removesuffix("_domains.bed.gz"): p for p in sorted(a.calder_dir.glob("*_domains.bed.gz"))}
    tad = {p.name.removesuffix(".tsv.gz"): p for p in sorted(a.tad_dir.glob("*.tsv.gz"))}
    if not cal:
        print(f"no CALDER domain files in {a.calder_dir}", file=sys.stderr)
        return 2
    with ThreadPoolExecutor(a.workers) as ex:
        parts = list(ex.map(lambda kv: read_calder(kv[1], kv[0]), cal.items()))
        parts += list(ex.map(lambda kv: read_tads(kv[1], kv[0]), tad.items()))
    df = pl.concat(parts).filter(pl.col("chrom").is_in(CHROMS) & (pl.col("end") > pl.col("start")))

    bad = df.filter((pl.col("kind") == "calder") & ~pl.col("label").is_in(LEVELS)).height
    if bad:
        print(f"{bad} CALDER domains with an unexpected label", file=sys.stderr)
        return 3
    order = {c: i for i, c in enumerate(CHROMS)}
    df = (df.with_columns(pl.col("chrom").replace_strict(order, return_dtype=pl.Int8).alias("_o"),
                          pl.col("start", "end").cast(pl.Int32))
            .sort("_o", "start", "AtlasID").drop("_o"))
    a.out.parent.mkdir(parents=True, exist_ok=True)
    df.write_parquet(a.out, compression="zstd", row_group_size=500_000, statistics=True)
    s = df.group_by("kind").agg(pl.len().alias("rows"), pl.col("AtlasID").n_unique().alias("maps"))
    print(s.sort("kind"))
    print(f"wrote {a.out} ({df.height:,} rows)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
