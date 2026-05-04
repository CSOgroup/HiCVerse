import polars as pl
import pandas as pd
import numpy as np
from config import METADATA_FILE, MCOOL_FILE_ATT

metadata = pd.read_csv(METADATA_FILE).replace([np.nan, np.inf, -np.inf], None)
#file_att = pd.read_csv(MCOOL_FILE_ATT, sep="\t")

def fetch_maps_metadata():
    df = metadata.copy()

    # df["AtlasEntryShort"] = (
    #     df["AtlasEntry"].str.split("_").str[0]
    #     + "_"
    #     + df["AtlasEntry"].str.split("_").str[1]
    #     + "_"
    #     + df["AtlasEntry"].str.split("_").str[2]
    # )
    # df = df.merge(
    #     file_att[["AtlasID", "AvailableResolutions"]],
    #     on="AtlasID",
    #     how="left",
    # ).drop(
    #     columns=[
    #         "AtlasEntry",
    #         "AtlasSampleGroup",
    #         "AtlasGermline"
    #     ]
    # ).rename(
    #     columns={
    #         "AtlasEntryShort": "AtlasEntry"
    #     }
    # )
    return df.to_dict(orient="records")

## convert to poalrs based fucntion win async for api endpoitn
#METADATA_FILE = '/mnt/ndata/karol/atlas_hic_public/metadata/metadata_freeze_2026-01-19.csv'
#MCOOL_FILE_ATT = '/mnt/ndata/karol/atlas_hic_public/file_info_meta/mcool_files'

def fetch_maps_metadata_polars():
    df = pl.read_csv(METADATA_FILE).with_columns(
        pl.col(pl.Utf8).str.replace(r'[\n\r]+', ' ', literal=False)
    ).with_columns(
        pl.col(pl.Float64).fill_null(0)
    )    
    return df.to_dicts()

## should I make async?
def list_maps_service():
    """List maps with short atlas entry and available resolutions."""
    df = metadata.copy()

    df["AtlasEntryShort"] = (
        df["AtlasEntry"].str.split("_").str[0]
        + "."
        + df["AtlasEntry"].str.split("_").str[1]
    )
    df = df.merge(
        file_att[["AtlasID", "AvailableResolutions"]],
        on="AtlasID",
        how="left",
    )
    return df.to_dict(orient="records")
