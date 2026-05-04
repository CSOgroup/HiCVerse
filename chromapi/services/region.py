"""
Core logic for querying contact data for a genomic region.
"""

import json
from pathlib import Path
from typing import Iterable, Literal

import polars as pl
from fastapi import HTTPException

from config import MAX_REGION_SIZE, CIS_NEW, METADATA_FILE


# --------------------------------------------------
# CONFIG
# --------------------------------------------------
CIS_NEW = Path(CIS_NEW)

SUPPORTED_RESOLUTIONS = {"10kbp", "50kbp", "100kbp"}

GROUP_SIZES = {
    "10kbp": 50,
    "50kbp": 100,
    "100kbp": 200,
}

BIN_TABLE_FILES = {
    "10kbp": "bins_10kbp.tsv",
    "50kbp": "bins_50kbp.tsv",
    "100kbp": "bins_100kbp.tsv",
}


# --------------------------------------------------
# STATIC TABLES
# --------------------------------------------------
BIN_TABLES: dict[str, pl.DataFrame] = {
    res: (
        pl.read_csv(
            CIS_NEW / "bin_tables" / fname,
            separator="\t",
            has_header=False,
            new_columns=["BinID", "chrom", "start", "end"],
        )
        .with_columns([
            pl.col("BinID").cast(pl.Int32),
            pl.col("chrom").cast(pl.Utf8),
            pl.col("start").cast(pl.Int64),
            pl.col("end").cast(pl.Int64),
        ])
    )
    for res, fname in BIN_TABLE_FILES.items()
}

M = (
    pl.read_csv(METADATA_FILE, has_header=True)
    .with_columns(pl.col("ChromAPI_ID").cast(pl.Int32))
)

META_SMALL = M.select([
    "ChromAPI_ID",
    "AtlasID",
    "AtlasCellLineage",
])

with open(CIS_NEW / "lookup_tables" / "AtlasID_to_chromAPI.json") as f:
    SAMPLE_TO_ID = {str(k): int(v) for k, v in json.load(f).items()}

ID_TO_SAMPLE = {v: k for k, v in SAMPLE_TO_ID.items()}


# --------------------------------------------------
# HELPERS
# --------------------------------------------------
def parse_samples(samples: str | Iterable[str]) -> list[str]:
    if isinstance(samples, str):
        samples = samples.split(",")
    return [str(s).strip() for s in samples if str(s).strip()]


def validate_resolution(resolution: str) -> None:
    if resolution not in SUPPORTED_RESOLUTIONS:
        raise HTTPException(
            400,
            f"Unsupported resolution: {resolution}. "
            f"Supported: {sorted(SUPPORTED_RESOLUTIONS)}",
        )


def group_num_from_id(chromapi_id: int, resolution: str) -> int:
    return chromapi_id // GROUP_SIZES[resolution]


def get_group_files(
    chrom: str,
    chromapi_ids: list[int],
    resolution: str,
) -> list[str]:
    """
    Expected layout:
    CIS_NEW / resolution / chrom / group_XXX.parquet
    """
    validate_resolution(resolution)

    base = CIS_NEW / resolution / chrom

    group_ids = sorted({
        group_num_from_id(cid, resolution)
        for cid in chromapi_ids
    })

    files = [
        base / f"group_{gid:03d}.parquet"
        for gid in group_ids
    ]

    return [str(f) for f in files if f.exists()]


def get_region_bin_bounds(
    chrom: str,
    start: int,
    end: int,
    resolution: str,
) -> tuple[int, int] | None:
    validate_resolution(resolution)

    bins = (
        BIN_TABLES[resolution]
        .filter(
            (pl.col("chrom") == chrom)
            & (pl.col("start") < end)
            & (pl.col("end") > start)
        )
        .select("BinID")
    )

    if bins.height == 0:
        return None

    ids = bins.get_column("BinID")
    return int(ids.min()), int(ids.max())


def get_region_max_dist_and_band(
    bin_min: int,
    bin_max: int,
) -> tuple[int, int]:
    max_dist = int(bin_max - bin_min)

    if max_dist < 0:
        raise HTTPException(400, "Invalid bin bounds")

    return max_dist, max_dist // 10


def _validate_region(
    chrom: str,
    start: int,
    end: int,
    resolution: str,
    samples: str | Iterable[str],
) -> tuple[list[str], list[int]]:
    validate_resolution(resolution)

    sample_list = parse_samples(samples)

    if not sample_list:
        raise HTTPException(400, "No samples provided")

    if start >= end:
        raise HTTPException(400, "start must be less than end")

    if (end - start) > MAX_REGION_SIZE:
        raise HTTPException(
            400,
            f"Region too large: {end - start} > {MAX_REGION_SIZE}",
        )

    missing = [s for s in sample_list if s not in SAMPLE_TO_ID]
    if missing:
        raise HTTPException(
            404,
            f"Unknown samples: {', '.join(missing[:10])}",
        )

    chromapi_ids = [int(SAMPLE_TO_ID[s]) for s in sample_list]

    return sample_list, chromapi_ids


# --------------------------------------------------
# SCAN
# --------------------------------------------------
def _scan_region_data(
    paths: list[str],
    chromapi_ids: list[int],
    bin_min: int,
    bin_max: int,
    max_dist: int,
    max_band_id: int,
) -> pl.LazyFrame:
    return (
        pl.scan_parquet(paths)
        .filter(
            pl.col("ChromAPI_ID").is_in(chromapi_ids)
            & (pl.col("BinID1") >= bin_min)
            & (pl.col("BinID1") <= bin_max)
            & (pl.col("BinID2") >= bin_min)
            & (pl.col("BinID2") <= bin_max)
            & (pl.col("dist") <= max_dist)
            & (pl.col("band_id") <= max_band_id)
        )
        .select([
            "BinID1",
            "BinID2",
            "dist",
            "band_id",
            "band_bucket",
            "RawCount",
            "BalancedCount",
            "KR_OE",
            "ChromAPI_ID",
        ])
    )


def _annotate_region(df: pl.DataFrame, resolution: str) -> pl.DataFrame:
    bins = BIN_TABLES[resolution]

    bins1 = bins.rename({
        "BinID": "BinID1",
        "chrom": "chrom1",
        "start": "start1",
        "end": "end1",
    })

    bins2 = bins.rename({
        "BinID": "BinID2",
        "chrom": "chrom2",
        "start": "start2",
        "end": "end2",
    })

    return (
        df.join(META_SMALL, on="ChromAPI_ID", how="left")
        .join(bins1, on="BinID1", how="left")
        .join(bins2, on="BinID2", how="left")
    )


def _clean_numeric(df: pl.DataFrame) -> pl.DataFrame:
    return df.with_columns([
        pl.col("RawCount").fill_null(0).cast(pl.Int64),

        pl.when(pl.col("BalancedCount").is_null() | pl.col("BalancedCount").is_nan())
        .then(0.0)
        .otherwise(pl.col("BalancedCount"))
        .cast(pl.Float64)
        .alias("BalancedCount"),

        pl.when(pl.col("KR_OE").is_null() | pl.col("KR_OE").is_nan())
        .then(0.0)
        .otherwise(pl.col("KR_OE"))
        .cast(pl.Float64)
        .alias("KR_OE"),
    ])


# --------------------------------------------------
# MAIN API FUNCTION
# --------------------------------------------------
def query_region_contacts(
    chrom: str,
    start: int,
    end: int,
    samples: str | list[str],
    resolution: Literal["10kbp", "50kbp", "100kbp"] = "10kbp",
    format: Literal["long", "wide"] = "long",
    value_col: Literal["RawCount", "BalancedCount", "KR_OE"] = "RawCount",
) -> pl.DataFrame:

    sample_list, chromapi_ids = _validate_region(
        chrom=chrom,
        start=start,
        end=end,
        resolution=resolution,
        samples=samples,
    )

    bounds = get_region_bin_bounds(
        chrom=chrom,
        start=start,
        end=end,
        resolution=resolution,
    )

    if bounds is None:
        return pl.DataFrame()

    bin_min, bin_max = bounds
    max_dist, max_band_id = get_region_max_dist_and_band(bin_min, bin_max)

    paths = get_group_files(
        chrom=chrom,
        chromapi_ids=chromapi_ids,
        resolution=resolution,
    )

    if not paths:
        return pl.DataFrame()

    df = (
        _scan_region_data(
            paths=paths,
            chromapi_ids=chromapi_ids,
            bin_min=bin_min,
            bin_max=bin_max,
            max_dist=max_dist,
            max_band_id=max_band_id,
        )
        .collect(streaming=True)
    )

    if df.is_empty():
        return df

    df = _clean_numeric(df)
    df = _annotate_region(df, resolution)

    if format == "long":
        return df.select([
            "chrom1", "start1", "end1",
            "chrom2", "start2", "end2",
            "dist",
            "band_id",
            "band_bucket",
            "RawCount",
            "BalancedCount",
            "KR_OE",
            "AtlasID",
            "AtlasCellLineage",
        ])

    if format == "wide":
        return df.pivot(
            values=value_col,
            index=[
                "BinID1", "BinID2",
                "chrom1", "start1", "end1",
                "chrom2", "start2", "end2",
                "dist", "band_id", "band_bucket",
            ],
            on="AtlasID",
        )

    raise HTTPException(400, f"Unsupported format: {format}")
