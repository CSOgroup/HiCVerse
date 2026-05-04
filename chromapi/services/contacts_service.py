"""
Contacts retrieval service for the Atlas project. This module provides functions to query and retrieve contact data from the Atlas database, including both cis.

"""
from pathlib import Path

from fastapi import HTTPException
from typing import Literal
from config import MAX_REGION_SIZE, CIS_PQ, METADATA_FILE

import polars as pl
import pandas as pd

import asyncio
from concurrent.futures import ThreadPoolExecutor

METADATA_DF = pl.read_csv(METADATA_FILE)
CHROMS = [f"chr{i}" for i in range(1, 23)] + ["chrX"]

BIN_TABLES = {
    '1Mbp' : pl.DataFrame(
        pd.read_csv(Path(CIS_PQ) / '1Mbp' /"bins_1Mbp.tsv",
                         sep='\t',
                    header=None,
                    names=['chrom', 'start', 'end']).reset_index().rename(columns={'index': 'BinID'})
        ),
    '100kbp' : pl.read_csv(Path(CIS_PQ) / '100kbp' /"bin_table_100kbp.tsv",
                            separator='\t',
                        has_header=False,
                        new_columns=['BinID', 'chrom', 'start', 'end']),
}

async def query_pixel(
    chrom1: str,
    start1: int,
    end1: int,
    chrom2: str,
    start2: int,
    end2: int,
    samples: str,
    resolution: Literal["10kbp", "100kbp", "1Mbp"] = "1Mbp"
    ):
    """Query pixel across atlas.
    """
    if resolution not in ['1Mbp', "100kbp"]:
        raise HTTPException(status_code=400, detail="Unsupported resolution. Supported: 1Mbp")
    if chrom1 != chrom2:
        raise HTTPException(status_code=400, detail="Currently only cis queries are supported")
    if start1 >= end1 or start2 >= end2:
        raise HTTPException(status_code=400, detail="start must be less than end")
                                             
    samples = [s.strip() for s in samples.split(",") if s.strip()]
    ## Dett Pixel table
    if resolution == '1Mbp':
        PIXEL_TABLE = BIN_TABLES['1Mbp']
    else:
        PIXEL_TABLE = BIN_TABLES['100kbp']
        
    df = PIXEL_TABLE.filter(
        (pl.col("chrom") == chrom1) &
        (pl.col("start") == start1) &
        (pl.col("end") == end1)
    )
    if df.height == 0:
        raise HTTPException(status_code=404, detail=f"Region {chrom1}:{start1}-{end1} not found in bin table")
    pix1id = df["BinID"].item()

    df = PIXEL_TABLE.filter(
        (pl.col("chrom") == chrom2) &
        (pl.col("start") == start2) &
        (pl.col("end") == end2)
    )
    if df.height == 0:
        raise HTTPException(status_code=404, detail=f"Region {chrom2}:{start2}-{end2} not found in bin table")
    pix2id = df["BinID"].item()
    
    ## retrieve data for each sample and concatenate
    dfs = []
    for sample in samples:
        pq_path = Path(CIS_PQ) / resolution / sample / f"{chrom1}.parquet"
        if not pq_path.exists():
            raise HTTPException(status_code=404, detail=f"Data for sample {sample} and chromosome {chrom1} not found")
        df = (
            pl.scan_parquet(str(pq_path))
            .filter(
                (pl.col("BinID1") == pix1id) &
                (pl.col("BinID2") == pix2id)
            )
            .with_columns(pl.lit(sample).alias("AtlasID"))
        )
        dfs.append(df)
    if not dfs:
        return []
    return pl.concat(dfs).collect().join(PIXEL_TABLE, left_on=["BinID1"],
                                            right_on="BinID",
                                            how="left").rename({"chrom": "chrom1", "start": "start1", "end": "end1"}).join(
        PIXEL_TABLE.rename({"BinID": "BinID2", "chrom": "chrom2", "start": "start2", "end": "end2"}),
        left_on=["BinID2"],
        right_on=["BinID2"],
        how="left"
    ).select(["AtlasID", "chrom1", "start1", "end1",
                        "chrom2", "start2", "end2",
                        "RawCount", "BalancedCount", "OE"])

# async def query_region_vs_chr(chrom: str,
#                               start: int,
#                               end: int,
#                          samples: str,
#                          resolution: Literal["10kbp", "100kbp", "1Mbp"] = "1Mbp",
#                          format: Literal["long", "wide"] = "long"):
#     """
#     Query contact data based on the provided parameters.
#     Retieves contact data for the specified regions and samples, and returns it in the desired format (long or wide).
#     """
        
#     if resolution not in ['1Mbp', "100kbp"]:
#         raise HTTPException(status_code=400, detail="Unsupported resolution. Supported: 1Mbp")
#     # Dummy checkes for valid input - to be replaced with actual data retrieval logic
#     # if end1 <= start1 or end2 <= start2:
#     #     raise HTTPException(status_code=400, detail="end must be greater than start")
#     # if (end1 - start1) > MAX_REGION_SIZE or (end2 - start2) > MAX_REGION_SIZE:
#     #     raise HTTPException(
#     #         status_code=400,
#     #         detail=f"Region too large. Max allowed is {MAX_REGION_SIZE} bp"
#     #     )
#     sample_list = [s.strip() for s in samples.split(",") if s.strip()]
#     if not sample_list:
#         raise HTTPException(status_code=400, detail="No valid samples provided")
        
#     PIXEL_TABLE = BIN_TABLES['1Mbp']
#     pix = PIXEL_TABLE.filter(
#         (pl.col("chrom") == chrom) &
#         (pl.col("start") < end) &
#         (pl.col("end") > start))
#     #min_pix, max_pix = pix["BinID"].min(), pix["BinID"].max()
#     regions_bins = pix.select(pl.col("BinID")).to_series()
#     # Collect data for each sample and concatenate
#     dfs = []
    
#     for sample in sample_list:
#         pq_path = Path(CIS_PQ) / resolution / sample / f"{chrom}.parquet"
#         if not pq_path.exists():
#             raise HTTPException(status_code=404, detail=f"Data for sample {sample} and chromosome {chrom} not found")
#         ## hwo shoudl retirve regions from pixels?
#         df = (
#             pl.scan_parquet(str(pq_path))
#             .filter(
#                 pl.col("BinID1").is_in(regions_bins) &
#                 pl.col("BinID2").is_in(regions_bins)
#             )
#             .with_columns(pl.lit(sample).alias("AtlasID"))
#         )
#         dfs.append(df)
#     if not dfs:
#         return []
#     return pl.concat(dfs).collect().join(PIXEL_TABLE, left_on=["BinID1"],
#                                          right_on="BinID",
#                                          how="left").rename({"chrom": "chrom1", "start": "start1", "end": "end1"}).join(
#         PIXEL_TABLE.rename({"BinID": "BinID2", "chrom": "chrom2", "start": "start2", "end": "end2"}),
#         left_on=["BinID2"],
#         right_on=["BinID2"],
#         how="left"
#     ).select(["AtlasID", "chrom1", "start1", "end1",
#                      "chrom2", "start2", "end2",
#                      "RawCount", "BalancedCount", "OE", "log2_OE"])

# async def load_sample(sample):
#     pq_path = Path(CIS_PQ) / resolution / sample / f"{chrom}.parquet"
#     if not pq_path.exists():
#         raise HTTPException(status_code=404, detail=f"Data for sample {sample} and chromosome {chrom} not found")
#     return (
#         pl.scan_parquet(str(pq_path))
#         .filter((pl.col("BinID1") >= bin_min[0]) & (pl.col("BinID1") <= bin_max[0]) &
#                 (pl.col("BinID2") >= bin_min[0]) & (pl.col("BinID2") <= bin_max[0]))
#         .with_columns(pl.lit(sample).alias("AtlasID"))
#     )

# async def query_all_samples(sample_list):
#     loop = asyncio.get_running_loop()
#     with ThreadPoolExecutor(max_workers=8) as pool:
#         tasks = [loop.run_in_executor(pool, load_sample, s) for s in sample_list]
#         return await asyncio.gather(*tasks)

# dfs = await query_all_samples(sample_list)

# from pathlib import Path
# from typing import Literal
# import polars as pl
# from fastapi import HTTPException
# import asyncio
# from concurrent.futures import ThreadPoolExecutor

async def query_region(
    chrom: str,
    start: int,
    end: int,
    samples: str,
    resolution: Literal["10kbp", "100kbp", "1Mbp"] = "1Mbp",
    format: Literal["long", "wide"] = "long"
):
    """
    Query contact data for a genomic region (region triangle) across multiple samples.
    Returns contacts within the region (upper-triangular submatrix) for all specified samples.
    """

    # --- Validate inputs ---
    if resolution not in ['1Mbp', '100kbp', '10kbp']:
        raise HTTPException(status_code=400, detail=f"Unsupported resolution: {resolution}")

    sample_list = [s.strip() for s in samples.split(",") if s.strip()]
    if not sample_list:
        raise HTTPException(status_code=400, detail="No valid samples provided")

    # --- Determine bin range for the region ---
    ## dummy for test    
    id_df = BIN_TABLES[resolution].filter(
        (pl.col("chrom") == chrom) &
        (pl.col("start") < end) &
        (pl.col("end") > start)
    ).select(pl.col("BinID"))

    # Get min/max BinID to define the region range
    min_max = id_df.select([
        pl.col("BinID").min().alias("min_bin"),
        pl.col("BinID").max().alias("max_bin")
    ]).to_dict()
    bin_min, bin_max = min_max["min_bin"].item(), min_max["max_bin"].item()

    if bin_min is None or bin_max is None:
        return pl.DataFrame()  # empty region

    # --- Async helper to load one sample ---
    def load_sample(sample: str):
        pq_path = Path(CIS_PQ) / resolution / sample / f"{chrom}.parquet"
        if not pq_path.exists():
            raise HTTPException(status_code=404, detail=f"Sample {sample} chromosome {chrom} not found")

        # Filter using bin ranges (leveraging sorted BinID1)
        return (
            pl.scan_parquet(str(pq_path))
            .filter(
                (pl.col("BinID1") >= bin_min) & (pl.col("BinID1") <= bin_max) &
                (pl.col("BinID2") >= bin_min) & (pl.col("BinID2") <= bin_max)
            )
            .with_columns(pl.lit(sample).alias("AtlasID"))
        )

    # --- Parallel load all samples ---
    loop = asyncio.get_running_loop()
    with ThreadPoolExecutor(max_workers=8) as pool:
        tasks = [loop.run_in_executor(pool, load_sample, s) for s in sample_list]
        dfs = await asyncio.gather(*tasks)

    if not dfs:
        return pl.DataFrame()

    # --- Concatenate all samples lazily ---
    all_samples_df = pl.concat(dfs)

    # --- Join bin coordinates (once, after concatenation) ---
    bin1_table = BIN_TABLES[resolution].rename({
        "BinID": "BinID1",
        "chrom": "chrom1",
        "start": "start1",
        "end": "end1"
    }).lazy()
    bin2_table = BIN_TABLES[resolution].rename({
        "BinID": "BinID2",
        "chrom": "chrom2",
        "start": "start2",
        "end": "end2"
    }).lazy()

    result = (
        all_samples_df
        .join(bin1_table, on="BinID1", how="left")
        .join(bin2_table, on="BinID2", how="left")
        .select([
            "AtlasID", "chrom1", "start1", "end1",
            "chrom2", "start2", "end2",
            "RawCount", "BalancedCount", "OE"
        ])
    )

    # --- Optional: wide format conversion ---
    if format == "wide":
        result = result.pivot(
            values="RawCount",
            index=["chrom1","start1","end1","chrom2","start2","end2"],
            columns="AtlasID"
        )
        
    return result.collect()
