# app/services/chrom_service.py
import json
from pathlib import Path
import polars as pl
from fastapi import HTTPException, status

from config import CIS_DATABASE, METADATA_FILE

METADATA_DF = pl.read_csv(METADATA_FILE)

# Chromosomes
CHROMS = [f"chr{i}" for i in range(1, 23)] + ["chrX"]

# Load lookup
with open(Path(CIS_DATABASE) / "meta" / "lookup_tables" / "api_id_to_group_10kbp.json") as f:
    GROUP_LOOK_10KBP = json.load(f)

S_GROUP_LOOK = {
    "10kbp": GROUP_LOOK_10KBP
}


def get_api_id(sample: str) -> int:
    match = (
        METADATA_DF
        .filter(pl.col("AtlasID") == sample)
        .select("ChromAPI_ID")
    )

    if match.height == 0:
        raise HTTPException(status_code=404, detail=f"Sample {sample} not found")
    if match.height > 1:
        raise HTTPException(status_code=500, detail=f"Duplicate sample {sample}")

    return match.item()


def query_chr_sample(chrom: str, sample: str, resolution: str) -> pl.DataFrame:
    """Heavy query: full chromosome for one sample"""

    # if chrom not in CHROMS:
    #     raise HTTPException(status_code=404, detail=f"Chromosome {chrom} not found")

    if resolution not in S_GROUP_LOOK:
        raise HTTPException(status_code=400, detail=f"Unsupported resolution {resolution}")

    api_id = get_api_id(sample)

    group_lookup = S_GROUP_LOOK[resolution]
    key = str(api_id)

    if key not in group_lookup:
        raise HTTPException(status_code=404, detail=f"Sample {sample} not in lookup")

    gr = int(group_lookup[key])
    gr_lbl = f"{gr:02d}"

    pq_path = Path(CIS_DATABASE) / f"cis_{resolution}" / chrom / f"{chrom}_group{gr_lbl}.parquet"

    if not pq_path.exists():
        raise HTTPException(status_code=404, detail=f"File not found: {pq_path}")

    return (
        pl.scan_parquet(str(pq_path))
        .filter(pl.col("ChromAPI_ID") == api_id)
        .with_columns(pl.lit(sample).alias("AtlasID"))
        .collect()
    )
