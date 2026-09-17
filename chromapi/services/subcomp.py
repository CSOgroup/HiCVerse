"""
Fetch subcompartment ranks for given samples and genomic region.

Layout: {SUB_PQ}/{resolution}/{chrom}.parquet
        One file per chrom, AtlasID column identifies the sample.
        Sorted by (AtlasID, start) for predicate-pushdown efficiency.
"""
from pathlib import Path
import polars as pl

from config import SUB_PQ, POLARS_S3_OPTIONS
from services.common import join_uri, validate_query_chrom


def _chrom_path(resolution: str, chrom: str) -> str:
    """Location of one chromosome's subcompartment parquet, local path or S3 URI.

    Validate here rather than at each of the four entry points: this is the single choke
    point every subcomp read goes through, and `chrom` arrives from a bare
    `str = Query(...)` on /compartments, which is not constrained by FastAPI's
    path-segment rule. Without this, `chrom=../../jobs/<id>/pixels` resolved outside
    SUB_PQ and chr_subcomp_mat returned the whole file. `resolution` is a Literal.

    The guard matters just as much now SUB_PQ can be an S3 URI: join_uri() concatenates
    rather than resolving, so a `..` segment is not collapsed away — it is passed to the
    object store, where the effect depends on the store rather than on us. Validation is
    what keeps that from being an interesting question.

    validate_query_chrom rather than validate_chrom: a syntactically fine chromosome with
    no parquet (chrY) used to come back as 200 and an empty profile.
    """
    return str(join_uri(SUB_PQ, resolution, f"{validate_query_chrom(chrom)}.parquet"))


def _scan_ranks(path: Path) -> pl.LazyFrame:
    """Scan a subcompartment parquet with Rank normalised to Float64.

    The two resolutions disagree on the dtype of Rank: 10kbp stores it as Float64, 50kbp
    as a string. Nothing downstream can tell, and the failure is silent in the worst way —
    aggregate_rank_profile takes .mean()/.std() of the column, which cannot be computed
    over strings, so every 50kbp rank profile came back empty and the endpoint answered
    404 "no subcompartment data" as though the samples had no coverage. The IGV
    subcompartment track never showed the problem because its renderer already does
    parseFloat(String(d.Rank)) client-side.

    Casting on read fixes both the /rank_profile and /compare_rank paths without a
    rebuild of the parquet, and is a no-op for the resolution that is already Float64.
    strict=False so an unparseable value becomes null rather than raising — a null rank is
    already handled everywhere (it breaks the line rather than being read as zero).
    """
    return pl.scan_parquet(str(path), storage_options=POLARS_S3_OPTIONS).with_columns(
        pl.col("Rank").cast(pl.Float64, strict=False)
    )


def _missing(path: str) -> bool:
    """Is this parquet absent or unreadable?

    A local Path could be asked with .exists(); an object store cannot, at least not
    without a request per call, and SUB_PQ may now be either. Attempting the scan answers
    the question for both, and answers the one that actually matters — the file being
    readable, rather than merely present.

    Scanning is lazy, so this reads the footer and not the data.
    """
    try:
        pl.scan_parquet(path, storage_options=POLARS_S3_OPTIONS).collect_schema()
        return False
    except Exception:
        return True


def available_subcomp_samples(resolution: str = "50kbp") -> set[str]:
    """Return the set of AtlasIDs present in the merged parquet for this resolution.

    Reads chr1 rather than listing the directory and taking the first file. Listing does
    not translate to an object store, and every chromosome carries the same sample set by
    construction (build_calder_db.py fails the build if they diverge), so there is nothing
    to be gained by discovering which files exist.
    """
    path = _chrom_path(resolution, "chr1")
    if _missing(path):
        return set()
    return set(
        pl.scan_parquet(path, storage_options=POLARS_S3_OPTIONS)
        .select("AtlasID")
        .collect()["AtlasID"]
        .to_list()
    )


def fetch_subcomp_long(samples, chrom, start, end, resolution="50kbp"):
    """Fetch subcompartment bins for a specific region (used by /region endpoint)."""
    path = _chrom_path(resolution, chrom)
    if _missing(path):
        return pl.DataFrame()
    return (
        _scan_ranks(path)
        .filter(pl.col("AtlasID").is_in(samples))
        .filter((pl.col("start") <= end) & (pl.col("end") >= start))
        .collect(engine="streaming")
    )


def fetch_subcomp_chrom(samples, chrom, resolution="50kbp"):
    """Fetch all bins on a chromosome — no region filter."""
    path = _chrom_path(resolution, chrom)
    if _missing(path):
        return pl.DataFrame()
    return (
        _scan_ranks(path)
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
    if _missing(path):
        return pl.DataFrame()
    return _scan_ranks(path).collect(engine="streaming")
