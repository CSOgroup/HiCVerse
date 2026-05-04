"""
Pixel neighborhood query service.

Given an arbitrary genomic anchor, resolve it to a Hi-C bin and return
all cis contacts involving that anchor bin within a selected bin distance.

This is the generic version of the promoter-contact query:
    promoter query = gene -> promoter bin(s) -> query_anchor_neighborhood()
    pixel query    = region -> anchor bin     -> query_anchor_neighborhood()
Pixel-centric query make more sense across resolutions. 
"""

import json
from pathlib import Path
from typing import Iterable

import polars as pl
from fastapi import HTTPException

from config import CIS_NEW, METADATA_FILE
from models.common import Resolution
from models.pixels import PixelAnchor

# --------------------------------------------------
# CONFIG
# --------------------------------------------------

GROUP_SIZE_MAP = {
    "10kbp": 50,
    "50kbp": 100,
    "100kbp": 200,
}

RESOLUTION_TO_BIN_BP = {
    "10kbp": 10_000,
    "50kbp": 50_000,
    "100kbp": 100_000,
}

# --------------------------------------------------
# STATIC DATA
# --------------------------------------------------

M = (
    pl.read_csv(METADATA_FILE, has_header=True)
    .with_columns(pl.col("ChromAPI_ID").cast(pl.Int64))
    .lazy()
)

with open(Path(CIS_NEW) / "lookup_tables" / "AtlasID_to_chromAPI.json") as f:
    SAMPLE_TO_ID = {k: int(v) for k, v in json.load(f).items()}


# --------------------------------------------------
# HELPERS
# --------------------------------------------------

def parse_samples(samples: str | Iterable[str]) -> list[str]:
    if isinstance(samples, str):
        return [s.strip() for s in samples.split(",") if s.strip()]
    return [str(s).strip() for s in samples if str(s).strip()]


def resolution_path(resolution: Resolution) -> Path:
    return Path(CIS_NEW) / resolution


def load_bins(resolution: Resolution) -> pl.DataFrame:
    path = Path(CIS_NEW) / "bin_tables" / f"bins_{resolution}.tsv"

    if not path.exists():
        raise HTTPException(404, f"Bin table not found for resolution {resolution}")

    return (
        pl.read_csv(
            path,
            separator="\t",
            has_header=False,
            new_columns=["BinID", "chrom", "start", "end"],
        )
        .with_columns(pl.col("chrom").cast(pl.Utf8))
    )

def get_group_size(resolution: Resolution) -> int:
    try:
        return GROUP_SIZE_MAP[resolution]
    except KeyError:
        raise HTTPException(400, f"Unsupported resolution: {resolution}")

def group_num_from_id(chromapi_id: int, resolution: Resolution) -> int:
    group_size = get_group_size(resolution)
    return chromapi_id // group_size

def group_path(resolution: Resolution, chrom: str, chromapi_id: int) -> Path:
    group_num = group_num_from_id(chromapi_id, resolution)
    return resolution_path(resolution) / chrom / f"group_{group_num:03d}.parquet"


def get_band_ids_for_distance(max_bin_distance: int) -> list[int]:    
    if max_bin_distance < 0:
        raise HTTPException(400, "max_bin_distance must be >= 0")
    # band_id already encodes distance in bins → just use max_bin_distance directly
    return list(range(max_bin_distance + 1))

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
# CORE QUERY ENGINE
# --------------------------------------------------

def query_anchor_neighborhood(
    chrom: str,
    anchor_bin_ids: list[int],
    samples: str | list[str],
    resolution: Resolution = "10kbp",
    max_bin_distance: int = 10,
) -> pl.DataFrame:
    sample_list = parse_samples(samples)

    if not sample_list:
        raise HTTPException(400, "No samples provided")

    if not anchor_bin_ids:
        raise HTTPException(400, "No anchor bins provided")

    missing = [s for s in sample_list if s not in SAMPLE_TO_ID]
    if missing:
        raise HTTPException(404, f"Unknown samples: {', '.join(missing[:10])}")

    chromapi_ids = [SAMPLE_TO_ID[s] for s in sample_list]
    allowed_band_ids = get_band_ids_for_distance(max_bin_distance)

    paths: list[str] = []

    for cid in chromapi_ids:
        path = group_path(resolution, chrom, cid)
        if path.exists():
            paths.append(str(path))

    paths = sorted(set(paths))

    if not paths:
        return pl.DataFrame()

    bins = load_bins(resolution)

    meta_lf = M.select(["ChromAPI_ID", "AtlasID"])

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

    out = (
        pl.scan_parquet(paths)
        .filter(
    pl.col("ChromAPI_ID").is_in(chromapi_ids)
    & (pl.col("dist") <= max_bin_distance)
    & (
        pl.col("BinID1").is_in(anchor_bin_ids)
        | pl.col("BinID2").is_in(anchor_bin_ids)
    )
        ).with_columns(
            pl.when(pl.col("BinID1").is_in(anchor_bin_ids))
            .then(pl.col("BinID1"))
            .otherwise(pl.col("BinID2"))
            .alias("anchor_bin_id")
        )
        .select([
            "anchor_bin_id",
            "BinID1",
            "BinID2",
            "dist",
            "band_id",
            "RawCount",
            "BalancedCount",
            "KR_OE",
            "ChromAPI_ID",
        ])
        .join(meta_lf, on="ChromAPI_ID", how="left")
        .join(bins1_lf, on="BinID1", how="left")
        .join(bins2_lf, on="BinID2", how="left")
        .drop("ChromAPI_ID")
        .select([
            "AtlasID",
            "chrom1", "start1", "end1",
            "chrom2", "start2", "end2",
            "dist",
            "band_id",
            "RawCount",
            "BalancedCount",
            "KR_OE",
        ])
        .collect()
    )

    return clean_float_columns(out)

# --------------------------------------------------
# PUBLIC PIXEL QUERY
# --------------------------------------------------

def query_pixel_neighborhood(
    anchor: PixelAnchor,
    samples: str | list[str],
    resolution: Resolution = "10kbp",
    max_bin_distance: int = 10,
) -> pl.DataFrame:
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
    )
