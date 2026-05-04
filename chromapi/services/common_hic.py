"""
Helper functions for the query engine.

Loads lookup tables and defines common functions for querying cis Hi-C data, such as parsing samples, determining group paths, and calculating band IDs based on distance. This module is used by the high_res_query service to efficiently retrieve promoter contact data from pre-processed Parquet files.

"""
import json
from pathlib import Path
import asyncio

from config import MAX_REGION_SIZE, CIS_DATABASE, METADATA_FILE

import polars as pl
from typing import Literal, Iterable

MAX_CONCURRENT_SCANS = 20  # ~cores on your machine
CIS_10KBP = f"{CIS_DATABASE}/cis_10kbp"

## for dev hardcode CIS_DATABASE
BINS = pl.read_csv(Path(CIS_DATABASE) / "bin_tables" / "bins_10kbp.tsv",
                    separator='\t',
                    has_header=False,
                    new_columns=['BinID', 'chrom', 'start', 'end']).with_columns(
    pl.col('chrom').cast(pl.Categorical)
)

M = pl.read_csv(METADATA_FILE, has_header=True).lazy()

## Load lookup tables
CHROM_TO_PROM = json.load(open(Path(CIS_DATABASE) / "lookup_tables" / "chr_to_prom.json"))
PROM_TO_CHROM = dict(zip(
    CHROM_TO_PROM.keys(),
    CHROM_TO_PROM.values()
))
PROM_LOOKUP = json.load(open(Path(CIS_DATABASE) / "lookup_tables" / "promoter_lookup_10kbp.json"))

SAMPLE_TO_ID = json.load(open(Path(CIS_DATABASE) / "lookup_tables" / "AtlasID_to_chromAPI.json"))
ID_TO_SAMPLE = dict(zip(SAMPLE_TO_ID.values(), SAMPLE_TO_ID.keys()))

GROUP_SIZE = 50

## DEV CONFIG
def parse_samples(samples: str | Iterable[str]) -> list[str]:
    if isinstance(samples, str):
        return [s.strip() for s in samples.split(",") if s.strip()]
    return [str(s).strip() for s in samples if str(s).strip()]

def group_num_from_id(chromapi_id: int) -> int:
    return chromapi_id // GROUP_SIZE + 1


def group_path(chrom: str, chromapi_id: int) -> Path:
    group_num = group_num_from_id(chromapi_id)
    return Path(CIS_10KBP) / chrom / f"{chrom}_group{group_num:02d}.parquet"

def get_band_ids_for_distance(max_bin_distance: int) -> list[int]:
    if max_bin_distance < 0:
        raise HTTPException(400, "max_bin_distance must be >= 0")
    return list(range(max_bin_distance // 10 + 1))
