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

from config import PQ_DB, PARQUET_GROUP_SIZE
from models.common import Resolution
from models.pixels import PixelAnchor
from state import state


# --------------------------------------------------
# Constants
# --------------------------------------------------

VALUE_COLUMN_DTYPES = {
    "RawCount": pl.Int32,
    "BalancedCount": pl.Float32,
    "KR_OE": pl.Float32,
}

DEFAULT_VALUE_COLUMNS = ["KR_OE"]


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


def resolution_path(resolution: Resolution) -> Path:
    return Path(PQ_DB) / str(resolution)


def get_group_size(resolution: Resolution) -> int:
    try:
        return PARQUET_GROUP_SIZE[str(resolution)]
    except KeyError:
        raise HTTPException(400, f"Unsupported resolution: {resolution}")


def group_num_from_id(chromapi_id: int, resolution: Resolution) -> int:
    return chromapi_id // get_group_size(resolution)


def group_path(resolution: Resolution, chrom: str, chromapi_id: int) -> Path:
    group_num = group_num_from_id(chromapi_id, resolution)
    return resolution_path(resolution) / chrom / f"group_{group_num:03d}.parquet"


def get_band_ids_for_distance(max_bin_distance: int) -> list[int]:
    if max_bin_distance < 0:
        raise HTTPException(400, "max_bin_distance must be >= 0")
    return list(range(max_bin_distance + 1))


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
    allowed_band_ids = get_band_ids_for_distance(max_bin_distance)

    paths = sorted({
        str(p)
        for cid in chromapi_ids
        if (p := group_path(resolution, chrom, cid)).exists()
    })

    if not paths:
        return pl.DataFrame()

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
        pl.scan_parquet(paths)
        .filter(
            pl.col("ChromAPI_ID").is_in(chromapi_ids)
            & pl.col("band_id").is_in(allowed_band_ids)
            & (pl.col("dist") <= max_bin_distance)
            & (
                pl.col("BinID1").is_in(anchor_bin_ids)
                | pl.col("BinID2").is_in(anchor_bin_ids)
            )
        )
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

def resolve_l1intact_anchor(
    uid: str,
    resolution: Resolution = "10kbp",
) -> tuple[str, list[int]]:

    ensure_metadata_loaded()

    if resolution != "10kbp":
        raise HTTPException(
            400,
            "L1INTACT_LOOKUP is currently available only at 10kbp resolution"
        )

    if uid not in state.L1INTACT_LOOKUP:
        raise HTTPException(404, f"Unknown intact L1 UID: {uid}")

    bin_id = int(state.L1INTACT_LOOKUP[uid])
    bins = load_bins(resolution)

    hit = (
        bins
        .filter(pl.col("BinID") == bin_id)
        .select("chrom")
    )

    if hit.is_empty():
        raise HTTPException(404, f"No chromosome found for BinID {bin_id}")

    chrom = hit["chrom"][0]

    return chrom, [bin_id]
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

def query_l1intact_contact_profile(
    uid: str,
    samples: str | Iterable[str],
    max_bin_distance: int = 100,
    value: str = "KR_OE",
) -> pl.DataFrame:

    chrom, anchor_bins = resolve_l1intact_anchor(uid)

    contacts = query_anchor_neighborhood(
        chrom=chrom,
        anchor_bin_ids=anchor_bins,
        samples=samples,
        resolution="10kbp",
        max_bin_distance=max_bin_distance,
        values=[value],
    )

    if contacts.is_empty():
        return contacts

    anchor_bin = anchor_bins[0]

    out = (
        contacts
        .with_columns([
            pl.when(pl.col("BinID1") == anchor_bin)
            .then(pl.col("BinID2"))
            .otherwise(pl.col("BinID1"))
            .alias("target_bin"),
        ])
        .with_columns([
            (pl.col("target_bin") - anchor_bin).alias("relative_bin")
        ])
        .group_by(["target_bin", "relative_bin"])
        .agg([
            pl.col(value).median().alias(f"median_{value}"),
            pl.col(value).count().alias("n_contacts"),
            pl.col("AtlasID").n_unique().alias("n_samples"),
        ])
        .with_columns([
            pl.when(pl.col(f"median_{value}") > 0)
            .then(pl.col(f"median_{value}").log(base=2))
            .otherwise(None)
            .alias(f"log2_median_{value}")
        ])
        .sort("relative_bin")
        .with_columns([
            pl.lit(uid).alias("l1_uid"),
            pl.lit(anchor_bin).alias("anchor_bin"),
        ])
    )

    return out

# # old code
# """
# Pixel neighborhood query service.

# Given an arbitrary genomic anchor, resolve it to a Hi-C bin and return
# all cis contacts involving that anchor bin within a selected bin distance.

# This is the generic version of the promoter-contact query:
#     promoter query = gene -> promoter bin(s) -> query_anchor_neighborhood()
#     pixel query    = region -> anchor bin     -> query_anchor_neighborhood()
# Pixel-centric query make more sense across resolutions. 
# """

# import json
# from pathlib import Path
# from typing import Iterable

# import polars as pl
# from fastapi import HTTPException

# from config import PQ_DB, META_MASTER
# from models.common import Resolution
# from models.pixels import PixelAnchor

# # --------------------------------------------------
# # CONFIG
# # --------------------------------------------------

# GROUP_SIZE_MAP = {
#     "10kbp": 50,
#     "50kbp": 100,
#     "100kbp": 200,
# }

# RESOLUTION_TO_BIN_BP = {
#     "10kbp": 10_000,
#     "50kbp": 50_000,
#     "100kbp": 100_000,
# }

# # --------------------------------------------------
# # STATIC DATA
# # --------------------------------------------------

# M = (
#     pl.read_csv(META_MASTER, has_header=True)
#     .with_columns(pl.col("ChromAPI_ID").cast(pl.Int64))
#     .lazy()
# )

# with open(Path(PQ_DB) / "lookup_tables" / "AtlasID_to_chromAPI.json") as f:
#     SAMPLE_TO_ID = {k: int(v) for k, v in json.load(f).items()}


# # --------------------------------------------------
# # HELPERS
# # --------------------------------------------------

# def parse_samples(samples: str | Iterable[str]) -> list[str]:
#     if isinstance(samples, str):
#         return [s.strip() for s in samples.split(",") if s.strip()]
#     return [str(s).strip() for s in samples if str(s).strip()]


# def resolution_path(resolution: Resolution) -> Path:
#     return Path(PQ_DB) / resolution


# def load_bins(resolution: Resolution) -> pl.DataFrame:
#     path = Path(PQ_DB) / "bin_tables" / f"bins_{resolution}.tsv"

#     if not path.exists():
#         raise HTTPException(404, f"Bin table not found for resolution {resolution}")

#     return (
#         pl.read_csv(
#             path,
#             separator="\t",
#             has_header=False,
#             new_columns=["BinID", "chrom", "start", "end"],
#         )
#         .with_columns(pl.col("chrom").cast(pl.Utf8))
#     )

# def get_group_size(resolution: Resolution) -> int:
#     try:
#         return GROUP_SIZE_MAP[resolution]
#     except KeyError:
#         raise HTTPException(400, f"Unsupported resolution: {resolution}")

# def group_num_from_id(chromapi_id: int, resolution: Resolution) -> int:
#     group_size = get_group_size(resolution)
#     return chromapi_id // group_size

# def group_path(resolution: Resolution, chrom: str, chromapi_id: int) -> Path:
#     group_num = group_num_from_id(chromapi_id, resolution)
#     return resolution_path(resolution) / chrom / f"group_{group_num:03d}.parquet"


# def get_band_ids_for_distance(max_bin_distance: int) -> list[int]:    
#     if max_bin_distance < 0:
#         raise HTTPException(400, "max_bin_distance must be >= 0")
#     # band_id already encodes distance in bins → just use max_bin_distance directly
#     return list(range(max_bin_distance + 1))

# def resolve_anchor_to_bin(
#     chrom: str,
#     start: int,
#     end: int,
#     bins: pl.DataFrame,
# ) -> int | None:
#     hit = (
#         bins.lazy()
#         .filter(
#             (pl.col("chrom") == chrom)
#             & (pl.col("start") <= start)
#             & (pl.col("end") >= end)
#         )
#         .select("BinID")
#         .collect()
#     )

#     if hit.is_empty():
#         return None

#     return int(hit["BinID"][0])

# def clean_float_columns(df: pl.DataFrame) -> pl.DataFrame:
#     if df.is_empty():
#         return df

#     return df.with_columns([
#         pl.when(pl.col(c).is_nan() | pl.col(c).is_infinite())
#         .then(None)
#         .otherwise(pl.col(c))
#         .alias(c)
#         for c, dtype in df.schema.items()
#         if dtype in (pl.Float32, pl.Float64)
#     ])


# # --------------------------------------------------
# # CORE QUERY ENGINE
# # --------------------------------------------------

# def query_anchor_neighborhood(
#     chrom: str,
#     anchor_bin_ids: list[int],
#     samples: str | list[str],
#     resolution: Resolution = "10kbp",
#     max_bin_distance: int = 10,
# ) -> pl.DataFrame:
#     sample_list = parse_samples(samples)

#     if not sample_list:
#         raise HTTPException(400, "No samples provided")

#     if not anchor_bin_ids:
#         raise HTTPException(400, "No anchor bins provided")

#     missing = [s for s in sample_list if s not in SAMPLE_TO_ID]
#     if missing:
#         raise HTTPException(404, f"Unknown samples: {', '.join(missing[:10])}")

#     chromapi_ids = [SAMPLE_TO_ID[s] for s in sample_list]
#     allowed_band_ids = get_band_ids_for_distance(max_bin_distance)

#     paths: list[str] = []

#     for cid in chromapi_ids:
#         path = group_path(resolution, chrom, cid)
#         if path.exists():
#             paths.append(str(path))

#     paths = sorted(set(paths))

#     if not paths:
#         return pl.DataFrame()

#     bins = load_bins(resolution)

#     meta_lf = M.select(["ChromAPI_ID", "AtlasID"])

#     bins1_lf = bins.lazy().select([
#         pl.col("BinID").alias("BinID1"),
#         pl.col("chrom").alias("chrom1"),
#         pl.col("start").alias("start1"),
#         pl.col("end").alias("end1"),
#     ])

#     bins2_lf = bins.lazy().select([
#         pl.col("BinID").alias("BinID2"),
#         pl.col("chrom").alias("chrom2"),
#         pl.col("start").alias("start2"),
#         pl.col("end").alias("end2"),
#     ])

#     out = (
#         pl.scan_parquet(paths)
#         .filter(
#     pl.col("ChromAPI_ID").is_in(chromapi_ids)
#     & (pl.col("dist") <= max_bin_distance)
#     & (
#         pl.col("BinID1").is_in(anchor_bin_ids)
#         | pl.col("BinID2").is_in(anchor_bin_ids)
#     )
#         ).with_columns(
#             pl.when(pl.col("BinID1").is_in(anchor_bin_ids))
#             .then(pl.col("BinID1"))
#             .otherwise(pl.col("BinID2"))
#             .alias("anchor_bin_id")
#         )
#         .select([
#             "anchor_bin_id",
#             "BinID1",
#             "BinID2",
#             "dist",
#             "band_id",
#             "RawCount",
#             "BalancedCount",
#             "KR_OE",
#             "ChromAPI_ID",
#         ])
#         .join(meta_lf, on="ChromAPI_ID", how="left")
#         .join(bins1_lf, on="BinID1", how="left")
#         .join(bins2_lf, on="BinID2", how="left")
#         .drop("ChromAPI_ID")
#         .select([
#             "AtlasID",
#             "chrom1", "start1", "end1",
#             "chrom2", "start2", "end2",
#             "dist",
#             "band_id",
#             "RawCount",
#             "BalancedCount",
#             "KR_OE",
#         ])
#         .collect()
#     )

#     return clean_float_columns(out)

# # --------------------------------------------------
# # PUBLIC PIXEL QUERY
# # --------------------------------------------------

# def query_pixel_neighborhood(
#     anchor: PixelAnchor,
#     samples: str | list[str],
#     resolution: Resolution = "10kbp",
#     max_bin_distance: int = 10,
# ) -> pl.DataFrame:
#     bins = load_bins(resolution)

#     anchor_bin = resolve_anchor_to_bin(
#         chrom=anchor.chrom,
#         start=anchor.start,
#         end=anchor.end,
#         bins=bins,
#     )

#     if anchor_bin is None:
#         raise HTTPException(
#             404,
#             f"No bin found for {anchor.chrom}:{anchor.start}-{anchor.end}",
#         )

#     return query_anchor_neighborhood(
#         chrom=anchor.chrom,
#         anchor_bin_ids=[anchor_bin],
#         samples=samples,
#         resolution=resolution,
#         max_bin_distance=max_bin_distance,
#     )
