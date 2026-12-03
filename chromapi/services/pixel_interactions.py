"""
Generic pixel-neighborhood query service.

Given one or more genomic anchor bins, return all cis contacts involving
those anchor bins within a selected bin distance.

This service generalizes promoter-contact queries:

    promoter query = gene/feature -> anchor bin(s) -> query_anchor_neighborhood()
    pixel query    = region       -> anchor bin    -> query_anchor_neighborhood()

Pixel-centric queries are resolution-aware and can operate across
10 kbp, 50 kbp, and 100 kbp datasets.
"""

from pathlib import Path
from typing import Iterable

import polars as pl
from fastapi import HTTPException

from constants.hic import DEFAULT_VALUE_COLUMNS, VALUE_COLUMN_DTYPES
from services.common import (
    band_expressions,
    validate_max_bin_distance,
    validate_query_chrom,
)
from services.contacts import anchor_window, scan_contacts
from models.common import Resolution
from models.pixels import PixelAnchor
from state import state


# --------------------------------------------------
# Constants
# --------------------------------------------------

# VALUE_COLUMN_DTYPES / DEFAULT_VALUE_COLUMNS: one definition, in constants/hic.py
# (this module used to keep its own copy).


# --------------------------------------------------
# State / metadata
# --------------------------------------------------

def ensure_metadata_loaded() -> None:
    if (
        state.M_main is None
        or not state.BIN_TABLES
        or not state.SAMPLE_TO_ID
    ):
        state.load()


# --------------------------------------------------
# Helpers
# --------------------------------------------------

def parse_samples(samples: str | Iterable[str]) -> list[str]:
    if isinstance(samples, str):
        return [s.strip() for s in samples.split(",") if s.strip()]
    return [str(s).strip() for s in samples if str(s).strip()]


def parse_value_columns(values: str | Iterable[str] | None) -> list[str]:
    if values is None:
        return DEFAULT_VALUE_COLUMNS

    if isinstance(values, str):
        cols = [v.strip() for v in values.split(",") if v.strip()]
    else:
        cols = [str(v).strip() for v in values if str(v).strip()]

    invalid = sorted(set(cols) - set(VALUE_COLUMN_DTYPES))
    if invalid:
        raise HTTPException(
            400,
            f"Unsupported value columns: {', '.join(invalid)}. "
            f"Allowed: {', '.join(VALUE_COLUMN_DTYPES)}",
        )

    return cols


def load_bins(resolution: Resolution) -> pl.DataFrame:
    ensure_metadata_loaded()

    res = str(resolution)
    if res not in state.BIN_TABLES:
        raise HTTPException(404, f"Bin table not found for resolution {res}")

    return (
        state.BIN_TABLES[res]
        .with_columns([
            pl.col("BinID").cast(pl.Int64),
            pl.col("chrom").cast(pl.Utf8),
            pl.col("start").cast(pl.Int64),
            pl.col("end").cast(pl.Int64),
        ])
    )


def resolve_anchor_to_bin(
    chrom: str,
    start: int,
    end: int,
    bins: pl.DataFrame,
) -> int | None:
    hit = (
        bins.lazy()
        .filter(
            (pl.col("chrom") == chrom)
            & (pl.col("start") <= start)
            & (pl.col("end") >= end)
        )
        .select("BinID")
        .limit(1)
        .collect()
    )

    if hit.is_empty():
        return None

    return int(hit["BinID"][0])


def clean_float_columns(df: pl.DataFrame) -> pl.DataFrame:
    if df.is_empty():
        return df

    return df.with_columns([
        pl.when(pl.col(c).is_nan() | pl.col(c).is_infinite())
        .then(None)
        .otherwise(pl.col(c))
        .alias(c)
        for c, dtype in df.schema.items()
        if dtype in (pl.Float32, pl.Float64)
    ])


# --------------------------------------------------
# Core query engine
# --------------------------------------------------

def query_anchor_neighborhood(
    chrom: str,
    anchor_bin_ids: list[int],
    samples: str | Iterable[str],
    resolution: Resolution = "10kbp",
    max_bin_distance: int = 10,
    values: str | Iterable[str] | None = None,
) -> pl.DataFrame:
    ensure_metadata_loaded()
    validate_query_chrom(chrom)

    value_cols = parse_value_columns(values)
    sample_to_id = state.SAMPLE_TO_ID

    sample_list = parse_samples(samples)
    if not sample_list:
        raise HTTPException(400, "No samples provided")

    if not anchor_bin_ids:
        raise HTTPException(400, "No anchor bins provided")

    anchor_bin_ids = sorted({int(x) for x in anchor_bin_ids})

    missing = [s for s in sample_list if s not in sample_to_id]
    if missing:
        raise HTTPException(404, f"Unknown samples: {', '.join(missing[:10])}")

    chromapi_ids = [int(sample_to_id[s]) for s in sample_list]
    validate_max_bin_distance(max_bin_distance)


    bins = load_bins(resolution)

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
        scan_contacts(str(resolution), chrom, chromapi_ids)
        .filter(
            # See the same note in services/promoters.py: the band predicate was implied
            # by the dist predicate beside it, and reading `band_id` as a stored column
            # broke this query against release 2, which does not write one.
            (pl.col("dist") <= max_bin_distance)
            & anchor_window(anchor_bin_ids, max_bin_distance)
            & (
                pl.col("BinID1").is_in(anchor_bin_ids)
                | pl.col("BinID2").is_in(anchor_bin_ids)
            )
        )
        .with_columns(band_expressions())
        .select(scan_cols)
        .with_columns([
            pl.when(pl.col("BinID1").is_in(anchor_bin_ids))
            .then(pl.col("BinID1"))
            .otherwise(pl.col("BinID2"))
            .alias("anchor_bin_id")
        ])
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
            "AtlasID",
            "anchor_bin_id",
            "BinID1",
            "BinID2",
            "chrom1", "start1", "end1",
            "chrom2", "start2", "end2",
            "dist",
            "band_id",
            *value_cols,
        ])
        .collect(engine="streaming")
    )

    return clean_float_columns(out)

# --------------------------------------------------
# Public pixel query
# --------------------------------------------------
def query_pixel_neighborhood(
    anchor: PixelAnchor,
    samples: str | Iterable[str],
    resolution: Resolution = "10kbp",
    max_bin_distance: int = 10,
    values: str | Iterable[str] | None = None,
) -> pl.DataFrame:
    validate_query_chrom(anchor.chrom)
    bins = load_bins(resolution)

    anchor_bin = resolve_anchor_to_bin(
        chrom=anchor.chrom,
        start=anchor.start,
        end=anchor.end,
        bins=bins,
    )

    if anchor_bin is None:
        raise HTTPException(
            404,
            f"No bin found for {anchor.chrom}:{anchor.start}-{anchor.end}",
        )

    return query_anchor_neighborhood(
        chrom=anchor.chrom,
        anchor_bin_ids=[anchor_bin],
        samples=samples,
        resolution=resolution,
        max_bin_distance=max_bin_distance,
        values=values,
    )

