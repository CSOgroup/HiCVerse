"""
Fetch subcompartment ranks for given samples and genomic region.
"""
from pathlib import Path
import polars as pl
from fastapi import HTTPException
from fastapi.concurrency import run_in_threadpool

from config import MAX_REGION_SIZE, SUB_PQ
# HARDCODE for dev

#SUB_PQ = '/mnt/ndata/karol/hicVerse/data/parquet_database/subcomps'

def _get_files(base_path, chrom, samples=None):
    if samples:
        return [
            base_path / s / f"{chrom}.parquet"
            for s in samples
            if (base_path / s / f"{chrom}.parquet").exists()
        ]
    return list(base_path.glob(f"*/{chrom}.parquet"))

def fetch_subcomp_long(samples, chrom, start, end, resolution="50kbp"):
    base_path = Path(SUB_PQ) / resolution
    files = _get_files(base_path, chrom, samples)

    if not files:
        return pl.DataFrame()

    dfs = [
        pl.scan_parquet(str(f)).with_columns(
            pl.lit(f.parent.name).alias("AtlasID")
        )
        for f in files
    ]

    return (
        pl.concat(dfs)
        .filter((pl.col("start") <= end) & (pl.col("end") >= start))
        .collect(engine="streaming")
    )

def chr_subcomp_mat(chrom, resolution="50kbp"):
    base_path = Path(SUB_PQ) / resolution
    files = _get_files(base_path, chrom)

    if not files:
        return pl.DataFrame()

    dfs = [
        pl.scan_parquet(str(f)).with_columns(
            pl.lit(f.parent.name).alias("AtlasID")
        )
        for f in files
    ]
    return pl.concat(dfs).collect(engine="streaming")


