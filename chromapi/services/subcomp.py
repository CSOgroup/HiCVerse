"""
Fetch subcompartment ranks for given samples and genomic region.

Layout: {SUB_PQ}/{resolution}/{chrom}.parquet
        One file per chrom, AtlasID column identifies the sample.
        Sorted by (AtlasID, start) for predicate-pushdown efficiency.
"""
from pathlib import Path
import polars as pl

from config import SUB_PQ


def _chrom_path(resolution: str, chrom: str) -> Path:
    return Path(SUB_PQ) / resolution / f"{chrom}.parquet"


def available_subcomp_samples(resolution: str = "50kbp") -> set[str]:
    """Return the set of AtlasIDs present in the merged parquet for this resolution."""
    files = sorted((Path(SUB_PQ) / resolution).glob("chr*.parquet"))
    if not files:
        return set()
    return set(
        pl.scan_parquet(str(files[0]))
        .select("AtlasID")
        .collect()["AtlasID"]
        .to_list()
    )


def fetch_subcomp_long(samples, chrom, start, end, resolution="50kbp"):
    """Fetch subcompartment bins for a specific region (used by /region endpoint)."""
    path = _chrom_path(resolution, chrom)
    if not path.exists():
        return pl.DataFrame()
    return (
        pl.scan_parquet(str(path))
        .filter(pl.col("AtlasID").is_in(samples))
        .filter((pl.col("start") <= end) & (pl.col("end") >= start))
        .collect(engine="streaming")
    )


def fetch_subcomp_chrom(samples, chrom, resolution="50kbp"):
    """Fetch all bins on a chromosome — no region filter."""
    path = _chrom_path(resolution, chrom)
    if not path.exists():
        return pl.DataFrame()
    return (
        pl.scan_parquet(str(path))
        .filter(pl.col("AtlasID").is_in(samples))
        .collect(engine="streaming")
    )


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


def pivot_to_matrix(df: pl.DataFrame) -> pl.DataFrame:
    """Pivot long-format subcomp data to a wide sample × bin matrix."""
    return df.pivot(index=["chrom", "start", "end"], on="AtlasID", values="Rank")


def chr_subcomp_mat(chrom, resolution="50kbp"):
    """Fetch all samples × all bins for a chromosome (used by matrix exports)."""
    path = _chrom_path(resolution, chrom)
    if not path.exists():
        return pl.DataFrame()
    return pl.scan_parquet(str(path)).collect(engine="streaming")
