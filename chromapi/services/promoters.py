"""
Query system for genomic features at 10kbp resolution. This is designed for querying promoter contacts, but can be extended to other features in the future. The main function is `query_promoter_contacts`, which takes a gene ID, a list of samples, and a maximum bin distance, and returns a DataFrame of contacts involving the promoter bins of the specified gene in the specified samples, filtered by the maximum bin distance.
"""

import json
from pathlib import Path
from typing import Iterable

import polars as pl
from fastapi import HTTPException

from config import CIS_NEW, METADATA_FILE

# --------------------------------------------------
# CONFIG
# --------------------------------------------------
# HARDCOSE FOR DEV
# CIS_NEW = '/mnt/ndata/karol/hicVerse/data/parquet_database'
# CIS_10KBP = '/mnt/ndata/karol/hicVerse/data/parquet_database/10kbp'
# METADATA_FILE = '/mnt/ndata/karol/atlas_hic_public/metadata/metadata_freeze_2026-01-19.csv'
CIS_10KBP = Path(CIS_NEW) / "10kbp"
GROUP_SIZE = 50
MAX_CONCURRENT_SCANS = 20

# --------------------------------------------------
# LOAD STATIC DATA
# --------------------------------------------------
# Bin table
BINS = (
    pl.read_csv(
        Path(CIS_NEW) / "bin_tables" / "bins_10kbp.tsv",
        separator="\t",
        has_header=False,
        new_columns=["BinID", "chrom", "start", "end"],
    )
    .with_columns(pl.col("chrom").cast(pl.Categorical))
)

# Metadata (lazy)
M = (
    pl.read_csv(METADATA_FILE, has_header=True)
    .with_columns(pl.col("ChromAPI_ID").cast(pl.Int64))
    .lazy()
)

# Lookup tables
with open(Path(CIS_NEW) / "lookup_tables" / "chr_to_prom.json") as f:
    PROM_TO_CHROM = json.load(f)  # gene -> chrom

with open(Path(CIS_NEW) / "lookup_tables" / "promoter_lookup_10kbp.json") as f:
    PROM_LOOKUP = json.load(f)

with open(Path(CIS_NEW) / "lookup_tables" / "AtlasID_to_chromAPI.json") as f:
    SAMPLE_TO_ID = json.load(f)

ID_TO_SAMPLE = {v: k for k, v in SAMPLE_TO_ID.items()}

# --------------------------------------------------
# HELPERS
# --------------------------------------------------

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
# MAIN QUERY
# --------------------------------------------------
def query_promoter_contacts(
    gene_id: str,
    samples: str | list[str],
    max_bin_distance: int = 10,
) -> pl.DataFrame:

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

    # minimal metadata join
    meta_lf = M.lazy().select(["ChromAPI_ID", "AtlasID"])

    bins1_lf = BINS.lazy().select([
        pl.col("BinID").alias("BinID1"),
        pl.col("chrom").alias("chrom1"),
        pl.col("start").alias("start1"),
        pl.col("end").alias("end1"),
    ])

    bins2_lf = BINS.lazy().select([
        pl.col("BinID").alias("BinID2"),
        pl.col("chrom").alias("chrom2"),
        pl.col("start").alias("start2"),
        pl.col("end").alias("end2"),
    ])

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
        .select([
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
            "chrom1", "start1", "end1",
            "chrom2", "start2", "end2",
            "dist",
            "band_id",
            "RawCount", "BalancedCount", "KR_OE",
            "AtlasID",
        ])
        .collect()
    )

    # clean floats
    return out.with_columns([
        pl.when(pl.col(c).is_nan() | pl.col(c).is_infinite())
        .then(None)
        .otherwise(pl.col(c))
        .alias(c)
        for c, dtype in out.schema.items()
        if dtype in (pl.Float32, pl.Float64)
    ])
## Previous working 
# def query_promoter_contacts(
#     gene_id: str,
#     samples: str | list[str],
#     max_bin_distance: int = 10,
# ) -> pl.DataFrame:

#     sample_list = parse_samples(samples)
#     if not sample_list:
#         raise HTTPException(400, "No samples provided")

#     # promoter bins
#     prom_bins = PROM_LOOKUP.get(gene_id)
#     if not prom_bins:
#         raise HTTPException(404, f"No promoter bins found for {gene_id}")
#     prom_bins = sorted({int(x) for x in prom_bins})

#     # chromosome
#     chrom = PROM_TO_CHROM.get(gene_id)
#     if chrom is None:
#         raise HTTPException(404, f"No chromosome found for promoter {gene_id}")

#     # validate samples
#     missing = [s for s in sample_list if s not in SAMPLE_TO_ID]
#     if missing:
#         raise HTTPException(404, f"Unknown samples: {', '.join(missing[:10])}")

#     chromapi_ids = [int(SAMPLE_TO_ID[s]) for s in sample_list]
#     allowed_band_ids = get_band_ids_for_distance(max_bin_distance)
#     print(f"Querying promoter contacts for {gene_id} on {chrom} with samples {', '.join(sample_list)} and max_bin_distance {max_bin_distance} (bands {allowed_band_ids})")

#     # resolve parquet paths (deduplicated)
#     paths = sorted({
#         str(group_path(chrom, cid))
#         for cid in chromapi_ids
#         if group_path(chrom, cid).exists()
#     })
#     print(f"{paths} files will be scanned for promoter contact query")

#     if not paths:
#         return pl.DataFrame()

#     # query
#     out = (
#         pl.scan_parquet(paths)
#         .filter(
#             pl.col("ChromAPI_ID").is_in(chromapi_ids)
#             & pl.col("band_id").is_in(allowed_band_ids)
#             & (pl.col("dist") <= max_bin_distance)
#             & (
#                 pl.col("BinID1").is_in(prom_bins)
#                 | pl.col("BinID2").is_in(prom_bins)
#             )
#         )
#         .select([
#             "BinID1",
#             "BinID2",
#             "dist",
#             "band_id",
#             "band_bucket",
#             "RawCount",
#             "BalancedCount",
#             "KR_OE",
#             "ChromAPI_ID",
#         ]).join(
#             M.select(["ChromAPI_ID", "AtlasID", "AtlasCellLineage"]),
#             on="ChromAPI_ID",
#             how="left",
#         ).drop("ChromAPI_ID")
#         .collect()
#     )
#     return out.with_columns(
#     [
#         pl.when(pl.col(c).is_nan() | pl.col(c).is_infinite())
#         .then(None)
#         .otherwise(pl.col(c))
#         .alias(c)
#         for c, dtype in out.schema.items()
#         if dtype in (pl.Float32, pl.Float64)
#     ]
# ).join(
#     ## Add loci
#     BINS.select([
#         pl.col("BinID").alias("BinID1"),
#         pl.col("chrom").alias("chrom1"),
#         pl.col("start").alias("start1"),
#         pl.col("end").alias("end1"),
#     ]), on="BinID1", how="left"
# ).join(
#     BINS.select([
#         pl.col("BinID").alias("BinID2"),
#         pl.col("chrom").alias("chrom2"),
#         pl.col("start").alias("start2"),
#         pl.col("end").alias("end2"),
#     ]), on="BinID2", how="left"
# ).select([
#     "chrom1", "start1", "end1",
#     "chrom2", "start2", "end2",
#     "band_id",
#     "RawCount", "BalancedCount", "KR_OE",
#     "AtlasID"
# ])

    

        # .with_columns([
        #     pl.lit(gene_id).alias("gene_id"),
        #     pl.lit(chrom).alias("chrom"),
        #     pl.when(pl.col("BinID1").is_in(prom_bins))
        #     .then(pl.col("BinID1"))
        #     .otherwise(pl.col("BinID2"))
        #     .alias("PromoterBin"),
        #     pl.when(pl.col("BinID1").is_in(prom_bins))
        #     .then(pl.col("BinID2"))
        #     .otherwise(pl.col("BinID1"))
        #     .alias("ContactBin"),
        # ])
 
# sams = ['SCA00774', 'SCA00666', 'SCA00667', 'SCA00668', 'SCA00669', 'SCA00670', 'SCA00671', 'SCA00672', 'SCA00673', 'SCA00674']

# # ## generate smple id with SCA00001
# # sams_l = [f"SCA{str(i).zfill(5)}" for i in range(1, 795)]

# result = query_promoter_contacts(
#     gene_id="BCL9",
#     samples=",".join(sams),
#     max_bin_distance=3
# )
