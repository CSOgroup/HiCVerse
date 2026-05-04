"""
Query system for genomic features.

This module provides an API endpoint to query promoter-centric contacts across the Hi-C atlas. It allows users to specify a gene of interest, a list of samples, and filtering parameters to retrieve relevant contact data from precomputed Parquet files.

"""
import json
from pathlib import Path
import asyncio

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse
from config import MAX_REGION_SIZE, CIS_PQ, METADATA_FILE

import pandas as pd
import polars as pl
from typing import Literal

# Adjust these to your local environment
MAX_CONCURRENT_SCANS = 20  # ~cores on your machine

## Loook-up table mapping gene_id to promoter bins (BinIDs) for 100kbp resolution
with open(f'{CIS_PQ}/lookup_tables/promoter_lookup.json', 'r') as f:
     PROMOTER_LOOKUP = json.load(f)
GENE_ANNOTATION = set(PROMOTER_LOOKUP.keys())
     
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
def prom_check(gene_id):
    """Check if gene_id is in the look up table and return associated promoter bins."""
    pixels = PROMOTER_LOOKUP.get(gene_id)
    if not pixels:
        raise HTTPException(404, f"No bins found for gene {gene_id}")
    return list(pixels)

async def query_promoter_contacts(
    gene_id: str,
    samples: str,
    resolution: Literal["100kbp"] = "100kbp",
    max_bin_distance: int = 10
):
    """Query promoter contact profiles for a given gene across specified samples and resolution."""

    if resolution != "100kbp":
        raise HTTPException(400, "Unsupported resolution")

    sample_list = [s.strip() for s in samples.split(",") if s.strip()]
    if not sample_list:
        raise HTTPException(400, "No samples provided")

    if gene_id not in GENE_ANNOTATION:
        raise HTTPException(404, f"Gene {gene_id} not found in annotation")
    
    pixels = PROMOTER_LOOKUP.get(gene_id)
    if not pixels:
        raise HTTPException(404, f"No bins found for gene {gene_id}")

    pixels = list(pixels)
    # get chrom from teh bin talbe (to optimize once I have bin lookup table)
    chrom = BIN_TABLES[resolution].filter(pl.col("BinID").is_in(pixels)).select("chrom").unique().to_series()[0]

    # Core filter reused for all files
    cond = (
        (pl.col("BinID1").is_in(pixels)) |
        (pl.col("BinID2").is_in(pixels))
    ) & (
        pl.col("distance") <= max_bin_distance
    )

    semaphore = asyncio.Semaphore(MAX_CONCURRENT_SCANS)
    
    async def scan_sample(sample: str):
        pq_path = Path(CIS_PQ) / resolution / sample / f"{chrom}.parquet"
        if not pq_path.exists():
            return None
        async with semaphore:
            # Run Polars scan/collect in a thread
            df = await asyncio.to_thread(
                lambda: (
                    pl.scan_parquet(str(pq_path))
                    .filter(cond)
                    .select([
                        "BinID1",
                        "BinID2",
                        "distance",
                        "RawCount",
                        "BalancedCount",
                        "OE"
                    ])
                    .with_columns(pl.lit(sample).alias("AtlasID"))
                    .collect()
                )
            )
            return df
        
    # Launch all sample scans concurrently, batched by semaphore
    results = await asyncio.gather(*(scan_sample(s) for s in sample_list))
    dfs = [df for df in results if df is not None]

    if not dfs:
        return []

    return pl.concat(dfs)
