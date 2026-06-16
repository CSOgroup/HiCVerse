"""
Fetch subcompartment ranks for given samples and genomic region.
"""
from pathlib import Path
import polars as pl
from fastapi import HTTPException
from fastapi.concurrency import run_in_threadpool

from config import MAX_REGION_SIZE, SUB_PQ

def _get_files(base_path, chrom, samples=None):
    if samples:
        return [
            base_path / s / f"{chrom}.parquet"
            for s in samples
            if (base_path / s / f"{chrom}.parquet").exists()
        ]
    return list(base_path.glob(f"*/{chrom}.parquet"))


def available_subcomp_samples(resolution: str = "50kbp") -> set[str]:
    """Return the set of sample directory names present at the given resolution."""
    base_path = Path(SUB_PQ) / resolution
    if not base_path.exists():
        return set()
    return {p.name for p in base_path.iterdir() if p.is_dir()}

def fetch_subcomp_long(samples, chrom, start, end, resolution="50kbp"):
    """Fetch subcompartment bins for a specific region (used by /region endpoint)."""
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


def fetch_subcomp_chrom(samples, chrom, resolution="50kbp"):
    """Fetch all bins on a chromosome — no region filter."""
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

    return pl.concat(dfs).collect(engine="streaming")


def aggregate_rank_profile(
    samples: list[str],
    chrom: str,
    resolution: str = "50kbp",
    start: int | None = None,
    end: int | None = None,
) -> tuple[pl.DataFrame, int]:
    """Mean ± std compartment rank per bin. Optionally restricted to [start, end).

    Returns (df, n_matched_samples).
    """
    available = available_subcomp_samples(resolution)
    matched = [s for s in samples if s in available]
    if not matched:
        return pl.DataFrame(), 0

    df = fetch_subcomp_chrom(matched, chrom, resolution)

    if df.is_empty():
        return pl.DataFrame(), len(matched)

    if start is not None and end is not None:
        df = df.filter((pl.col("start") >= start) & (pl.col("end") <= end))

    if df.is_empty():
        return pl.DataFrame(), len(matched)

    result = (
        df
        .group_by(["start", "end"])
        .agg([
            pl.col("Rank").mean().alias("mean_rank"),
            pl.col("Rank").std(ddof=1).alias("std_rank"),
            pl.col("AtlasID").n_unique().alias("n_samples"),
        ])
        .sort("start")
    )
    return result, len(matched)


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


