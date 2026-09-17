"""
Query system for genomic features at 10kbp resolution. This is
designed for querying promoter contacts, but can be extended to other
features in the future. The main function is
`query_promoter_contacts`, which takes a gene ID, a list of samples,
and a maximum bin distance, and returns a DataFrame of contacts
involving the promoter bins of the specified gene in the specified
samples, filtered by the maximum bin distance.

# TODO:
# Add pydantic.
"""
from pathlib import Path
from typing import Iterable

import polars as pl
from fastapi import HTTPException

from config import PARQUET_GROUP_SIZE, PQ_DB, POLARS_S3_OPTIONS, USE_S3
from services.common import (
    ensure_metadata_loaded,
    join_uri,
    parse_samples,
    parse_allowed_columns,
    band_expressions,
    validate_max_bin_distance,
    grouped_parquet_path,
)
from constants.hic import VALUE_COLUMN_DTYPES, DEFAULT_VALUE_COLUMNS
from state import state

# --------------------------------------------------
# CONFIG
# --------------------------------------------------
MAX_CONCURRENT_SCANS = 20
# --------------------------------------------------
# HELPERS
# --------------------------------------------------
CIS_10KBP = join_uri(PQ_DB, "10kbp")

def group_path(chrom: str, chromapi_id: int) -> str:
    return grouped_parquet_path(
        CIS_10KBP,
        chrom,
        chromapi_id,
        # This service is 10kbp-only (CIS_10KBP above), so it reads that one entry
        # rather than keeping its own copy of the number.
        group_size=PARQUET_GROUP_SIZE["10kbp"],
    )
# --------------------------------------------------
# MAIN QUERY FUNCTIONS
# --------------------------------------------------
def query_promoter_contacts(
    gene_id: str,
    samples: str | list[str],
    max_bin_distance: int = 10,
    values: str | Iterable[str] | None = None,
) -> pl.DataFrame:

    ensure_metadata_loaded()

    prom_lookup = state.PROM_LOOKUP
    prom_to_chrom = state.PROM_TO_CHROM
    sample_to_id = state.SAMPLE_TO_ID

    value_cols = parse_allowed_columns(
        values,
        allowed=VALUE_COLUMN_DTYPES.keys(),
        default=DEFAULT_VALUE_COLUMNS,
        field_name="value columns",
    )
    
    sample_list = parse_samples(samples)
    if not sample_list:
        raise HTTPException(400, "No samples provided")

    prom_bins = prom_lookup.get(gene_id)
    if not prom_bins:
        raise HTTPException(404, f"No promoter bins found for {gene_id}")
    prom_bins = sorted({int(x) for x in prom_bins})

    chrom = prom_to_chrom.get(gene_id)
    if chrom is None:
        raise HTTPException(404, f"No chromosome found for promoter {gene_id}")

    missing = [s for s in sample_list if s not in sample_to_id]
    if missing:
        raise HTTPException(404, f"Unknown samples: {', '.join(missing[:10])}")

    chromapi_ids = [int(sample_to_id[s]) for s in sample_list]
    validate_max_bin_distance(max_bin_distance)

    
    # Local filesystem: keep only existing parquet groups.
    # S3: existence checks are expensive / unavailable, so trust path generation.
    if USE_S3:
        paths = sorted({
            group_path(chrom, cid)
            for cid in chromapi_ids
        })
    else:
        paths = sorted({
            str(p)
            for cid in chromapi_ids
            for p in [Path(group_path(chrom, cid))]
            if p.exists()
        })
    
    if not paths:
        return pl.DataFrame()

    meta_lf = (
        state.M_main
        .select(["AtlasID", "ChromAPI_ID"])
        .with_columns([
            pl.col("AtlasID").cast(pl.Utf8),
            pl.col("ChromAPI_ID").cast(pl.Int64),
        ])
        .unique()
        .lazy()
    )
    bins = (
        state.BIN_TABLES["10kbp"]
        .with_columns([
            pl.col("BinID").cast(pl.Int64),
            pl.col("chrom").cast(pl.Utf8),
            pl.col("start").cast(pl.Int64),
            pl.col("end").cast(pl.Int64),
        ])
    )

    bins1_lf = bins.lazy().select([
        pl.col("BinID").alias("BinID1"),
        pl.col("chrom").alias("chrom1"),
        pl.col("start").alias("start1"),
        pl.col("end").alias("end1"),
    ])

    bins2_lf = bins.lazy().select([
        pl.col("BinID").alias("BinID2"),
        pl.col("chrom").alias("chrom2"),
        pl.col("start").alias("start2"),
        pl.col("end").alias("end2"),
    ])

    scan_cols = [
        "BinID1",
        "BinID2",
        "dist",
        "band_id",
        "ChromAPI_ID",
        *value_cols,
    ]

    out = (
        pl.scan_parquet(
            paths,
            storage_options=POLARS_S3_OPTIONS if USE_S3 else None,
        )
        .filter(
            # No band_id predicate: `band_id` is `dist // 10`, so `dist <= max_bin_distance`
            # already implies `band_id <= max_bin_distance` — the band clause that used to
            # sit here selected nothing extra. It also read a stored column that release 2
            # does not have, which made this query fail outright against db_parquet_v2.
            pl.col("ChromAPI_ID").is_in(chromapi_ids)
            & (pl.col("dist") <= max_bin_distance)
            & (
                pl.col("BinID1").is_in(prom_bins)
                | pl.col("BinID2").is_in(prom_bins)
            )
        )
        .with_columns(band_expressions())
        .select(scan_cols)  # column pruning happens here
        .join(meta_lf, on="ChromAPI_ID", how="left")
        .join(bins1_lf, on="BinID1", how="left")
        .join(bins2_lf, on="BinID2", how="left")
        .drop("ChromAPI_ID")
        .with_columns([
            pl.col(c).cast(dtype)
            for c, dtype in VALUE_COLUMN_DTYPES.items()
            if c in value_cols
        ])
        .select([
            "BinID1", "BinID2",
            "chrom1", "start1", "end1",
            "chrom2", "start2", "end2",
            "dist",
            "band_id",
            *value_cols,
            "AtlasID",
        ])
        .collect(engine="streaming")
    )

    return out.with_columns([
        pl.when(pl.col(c).is_nan() | pl.col(c).is_infinite())
        .then(None)
        .otherwise(pl.col(c))
        .alias(c)
        for c, dtype in out.schema.items()
        if dtype in (pl.Float32, pl.Float64)
    ])

# --------------------------------------------------
# PROMOTER CONTACT PROFILES - FRONTED
# --------------------------------------------------
def query_promoter_contact_profile(
    gene_id: str,
    samples: str | list[str],
    max_bin_distance: int = 100,
) -> pl.DataFrame:
    """Query promoter contact profile for a given gene and samples.
    For visualization. Uses KR_OE as the default value column, but can be extended to support others in the future.
    """
    contacts = query_promoter_contacts(
        gene_id=gene_id,
        samples=samples,
        max_bin_distance=max_bin_distance,
    )

    if contacts.is_empty():
        return contacts

    prom_bins = sorted({int(x) for x in state.PROM_LOOKUP[gene_id]})
    prom_bin = prom_bins[0]  # or choose canonical/middle promoter bin

    out = (
        contacts
        .with_columns([
            pl.when(pl.col("BinID1").is_in(prom_bins))
            .then(pl.col("BinID2"))
            .otherwise(pl.col("BinID1"))
            .alias("target_bin"),

            pl.when(pl.col("BinID1").is_in(prom_bins))
            .then(pl.col("start2"))
            .otherwise(pl.col("start1"))
            .alias("target_start"),

            pl.when(pl.col("BinID1").is_in(prom_bins))
            .then(pl.col("end2"))
            .otherwise(pl.col("end1"))
            .alias("target_end"),

            # The chromosome came along with start/end in the same join and was simply
            # not selected, which left the response giving an interval without saying
            # which chromosome it was on — resolvable only by re-deriving it from the
            # gene. Free to carry: same pick, same row.
            pl.when(pl.col("BinID1").is_in(prom_bins))
            .then(pl.col("chrom2"))
            .otherwise(pl.col("chrom1"))
            .alias("target_chrom"),
        ])
        .with_columns([
            (pl.col("target_bin") - prom_bin).alias("relative_bin"),
        ])
        .group_by(["target_bin", "target_chrom", "target_start", "target_end", "relative_bin"])
        .agg([
            pl.col("KR_OE").median().alias("median_KR_OE"),
            pl.col("KR_OE").count().alias("n_contacts"),
            pl.col("AtlasID").n_unique().alias("n_samples"),
        ])
        .sort("relative_bin")
    ).with_columns([
        pl.when(pl.col("median_KR_OE") > 0)
        .then(pl.col("median_KR_OE").log(base=2))
        .otherwise(None)
        .alias("log2_median_KR_OE")
    ])

    # Fill missing bins with 0 so the profile line has no gaps (data sparsity)
    full_range = pl.DataFrame({"relative_bin": list(range(-max_bin_distance, max_bin_distance + 1))})
    out = (
        full_range
        .join(out, on="relative_bin", how="left")
        .with_columns([
            pl.col("log2_median_KR_OE").fill_null(0.0),
            pl.col("median_KR_OE").fill_null(0.0),
            pl.col("n_contacts").fill_null(0),
            pl.col("n_samples").fill_null(0),
        ])
        .sort("relative_bin")
    )

    return out

def query_promoter_sample_heatmap(
    gene_id: str,
    samples: str | list[str],
    max_bin_distance: int = 100,
    value: str = "KR_OE",
) -> pl.DataFrame:
    contacts = query_promoter_contacts(
        gene_id=gene_id,
        samples=samples,
        max_bin_distance=max_bin_distance,
        values=[value],
    )

    if contacts.is_empty():
        return contacts

    prom_bins = sorted({int(x) for x in state.PROM_LOOKUP[gene_id]})
    prom_bin = prom_bins[0]

    value_col = value
    log_col = f"log2_{value}"

    out = (
        contacts
        .with_columns([
            pl.when(pl.col("BinID1").is_in(prom_bins))
            .then(pl.col("BinID2"))
            .otherwise(pl.col("BinID1"))
            .alias("target_bin"),

            pl.when(pl.col("BinID1").is_in(prom_bins))
            .then(pl.col("start2"))
            .otherwise(pl.col("start1"))
            .alias("target_start"),

            pl.when(pl.col("BinID1").is_in(prom_bins))
            .then(pl.col("end2"))
            .otherwise(pl.col("end1"))
            .alias("target_end"),

            # Same as the profile above: chrom rides along in the join already, and
            # without it the response gives an interval with no chromosome.
            pl.when(pl.col("BinID1").is_in(prom_bins))
            .then(pl.col("chrom2"))
            .otherwise(pl.col("chrom1"))
            .alias("target_chrom"),
        ])
        .with_columns([
            (pl.col("target_bin") - prom_bin).alias("relative_bin"),
        ])
        .group_by(["AtlasID", "target_bin", "target_chrom", "target_start", "target_end", "relative_bin"])
        .agg([
            pl.col(value_col).median().alias(value_col),
        ])
        .with_columns([
            pl.when(pl.col(value_col).is_not_null() & (pl.col(value_col) > 0))
            .then(pl.col(value_col).log(base=2))
            .otherwise(None)
            .alias(log_col)
        ])
        .sort(["AtlasID", "relative_bin"])
    )

    return out
