"""
Query system for genomic features at 10kbp resolution. This is designed for querying promoter contacts, but can be extended to other features in the future. The main function is `query_promoter_contacts`, which takes a gene ID, a list of samples, and a maximum bin distance, and returns a DataFrame of contacts involving the promoter bins of the specified gene in the specified samples, filtered by the maximum bin distance.

# TODO:
# Add pydantic.
# Every query builds bin1 and bin2. Cache it.
"""

import json
from pathlib import Path
from typing import Iterable

import polars as pl
from fastapi import HTTPException

from config import PQ_DB, META_DIR
from state import state

# --------------------------------------------------
# CONFIG
# --------------------------------------------------
CIS_10KBP = Path(PQ_DB) / "10kbp"
GROUP_SIZE = 50
MAX_CONCURRENT_SCANS = 20

# --------------------------------------------------
# LOAD STATIC DATA
# --------------------------------------------------

# Lookup tables
with open(Path(META_DIR) / "lookup_tables" / "chr_to_prom.json") as f:
    PROM_TO_CHROM = json.load(f)  # gene -> chrom

with open(Path(META_DIR) / "lookup_tables" / "promoter_lookup_10kbp.json") as f:
    PROM_LOOKUP = json.load(f)

with open(Path(META_DIR) / "lookup_tables" / "AtlasID_to_chromAPI.json") as f:
    SAMPLE_TO_ID = json.load(f)

ID_TO_SAMPLE = {v: k for k, v in SAMPLE_TO_ID.items()}

# --------------------------------------------------
# HELPERS
# --------------------------------------------------
def ensure_metadata_loaded():
    if state.M_main is None or not state.BIN_TABLES:
        state.load()

VALUE_COLUMN_DTYPES = {
    "RawCount": pl.Int32,
    "BalancedCount": pl.Float32,
    "KR_OE": pl.Float32,
}

DEFAULT_VALUE_COLUMNS = ["KR_OE"]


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

def parse_samples(samples: str | Iterable[str]) -> list[str]:
    if isinstance(samples, str):
        return [s.strip() for s in samples.split(",") if s.strip()]
    return [str(s).strip() for s in samples if str(s).strip()]

def group_num_from_id(chromapi_id: int) -> int:
    return chromapi_id // GROUP_SIZE

def group_path(chrom: str, chromapi_id: int) -> Path:
    group_num = group_num_from_id(chromapi_id)
    return Path(CIS_10KBP) / chrom / f"group_{group_num:03d}.parquet"

def get_band_ids_for_distance(max_bin_distance: int) -> list[int]:
    if max_bin_distance < 0:
        raise HTTPException(400, "max_bin_distance must be >= 0")
    return list(range(max_bin_distance // 10 + 1))

# --------------------------------------------------
# MAIN QUERY FUNCTIONS
# --------------------------------------------------
def query_promoter_contacts(
    gene_id: str,
    samples: str | list[str],
    max_bin_distance: int = 10,
    values: str | Iterable[str] | None = None,
) -> pl.DataFrame:
    value_cols = parse_value_columns(values)

    sample_list = parse_samples(samples)
    if not sample_list:
        raise HTTPException(400, "No samples provided")

    prom_bins = PROM_LOOKUP.get(gene_id)
    if not prom_bins:
        raise HTTPException(404, f"No promoter bins found for {gene_id}")
    prom_bins = sorted({int(x) for x in prom_bins})

    chrom = PROM_TO_CHROM.get(gene_id)
    if chrom is None:
        raise HTTPException(404, f"No chromosome found for promoter {gene_id}")

    missing = [s for s in sample_list if s not in SAMPLE_TO_ID]
    if missing:
        raise HTTPException(404, f"Unknown samples: {', '.join(missing[:10])}")

    chromapi_ids = [int(SAMPLE_TO_ID[s]) for s in sample_list]
    allowed_band_ids = get_band_ids_for_distance(max_bin_distance)

    # resolve paths (clean + no double calls)
    paths = []
    for cid in chromapi_ids:
        p = group_path(chrom, cid)
        if p.exists():
            paths.append(str(p))
    paths = sorted(set(paths))

    if not paths:
        return pl.DataFrame()

    # Ensure metadata is loaded
    ensure_metadata_loaded()
    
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
        pl.scan_parquet(paths)
        .filter(
            pl.col("ChromAPI_ID").is_in(chromapi_ids)
            & pl.col("band_id").is_in(allowed_band_ids)
            & (pl.col("dist") <= max_bin_distance)
            & (
                pl.col("BinID1").is_in(prom_bins)
                | pl.col("BinID2").is_in(prom_bins)
            )
        )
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

    prom_bins = sorted({int(x) for x in PROM_LOOKUP[gene_id]})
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
        ])
        .with_columns([
            (pl.col("target_bin") - prom_bin).alias("relative_bin"),
        ])
        .group_by(["target_bin", "target_start", "target_end", "relative_bin"])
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

    prom_bins = sorted({int(x) for x in PROM_LOOKUP[gene_id]})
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
        ])
        .with_columns([
            (pl.col("target_bin") - prom_bin).alias("relative_bin"),
        ])
        .group_by(["AtlasID", "target_bin", "target_start", "target_end", "relative_bin"])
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
