# routers/maps.py
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse, Response
from typing import Literal

import os
import pandas as pd

from config import MCOOL_ROOT
from core.limits import heavy_semaphore

from services import (
    maps_service,
    contacts_service,
    feature_service,
    chrom_service,
    high_res_query,
)

from services.maps_service import list_maps_service

router = APIRouter()

@router.get("/maps")
def list_maps():
    return list_maps_service()

@router.get("/maps/filter")
def filter_maps(
    cell_type: str = Query(None),
    organ: str = Query(None),
    assay: str = Query(None),
    disease: str = Query(None)
):
    df = pd.DataFrame(maps_service.list_maps_service())

    if cell_type:
        df = df[df['AtlasCellType'].str.contains(cell_type, case=False, na=False)]
    if organ:
        df = df[df['AtlasOrgan'].str.contains(organ, case=False, na=False)]
    if assay:
        df = df[df['Assay'].str.contains(assay, case=False, na=False)]
    if disease:
        df = df[df['DiseaseType'].str.contains(disease, case=False, na=False)]

    return JSONResponse(df.to_dict(orient='records'))

@router.get("/maps/{atlas_id}/mcool")
def download_mcool(atlas_id: str):
    path = os.path.join(MCOOL_ROOT, f"{atlas_id}.mcool")
    if not os.path.isfile(path):
        raise HTTPException(status_code=404, detail=f".mcool file for {atlas_id} not found")
    
    return FileResponse(
        path,
        media_type="application/octet-stream",
        filename=f"{atlas_id}.mcool"
    )

# @router.get("/maps"/cis/fetch")
# async def fetch_cis_interactions(
#     chrom: str,
#     start: int,
#     end: int,
#     samples: str,
#     resolution: Literal["10kbp", "100kbp", "1Mbp"] = "1Mbp",
#     format : Literal["long", "wide"] = "long"
# ):
#     r = await contacts_service.query_region_vs_chr(
#         chrom, start, end, samples, resolution, format
#     )
#     return JSONResponse(r.to_dict(as_series=False))

@router.get("/maps/fetch_meta")
def fetch_metadata():
    return maps_service.fetch_maps_metadata()


@router.get("/maps/cis/fetch_chr_by_sample")
def query_chr_sample_endpoint(
    chrom: str,
    sample: str,
    resolution: str
):
    if not heavy_semaphore.acquire(blocking=False):
        raise HTTPException(
            status_code=503,
            detail="Too many heavy queries running. Try again later."
        )
    try:
        df = chrom_service.query_chr_sample(chrom, sample, resolution)
        return JSONResponse(content=df.to_dict(as_series=False))
    finally:
        heavy_semaphore.release()
        
@router.get("/maps/cis/query_pixel")
async def query_cis_pixel(
    chrom1: str,
    start1: int,
    end1: int,
    chrom2: str,
    start2: int,
    end2: int,
    samples: str,
    resolution: Literal["10kbp", "100kbp", "1Mbp"] = "1Mbp"
):
    r = await contacts_service.query_pixel(
        chrom1, start1, end1, chrom2, start2, end2, samples, resolution
    )
    return JSONResponse(r.to_dict(as_series=False))

@router.get("/maps/cis/query_region")
async def query_region(
    chrom: str,
    start: int,
    end: int,
    samples: str,
    resolution: Literal["10kbp", "100kbp", "1Mbp"] = "1Mbp",
    format : Literal["long", "wide"] = "long"
):
    r = await contacts_service.query_region(
        chrom, start, end, samples, resolution, format
    )
    return JSONResponse(r.to_dict(as_series=False))

## endpoint for promoter query
@router.get("/maps/cis/query_promoter")
async def query_promoter(
    gene_id: str,
    samples: str,
    resolution: Literal["100kbp"] = "100kbp",
    max_bin_distance: int = 10
):
    r = await feature_service.query_promoter_contacts(
        gene_id, samples, resolution, max_bin_distance
    )
    return JSONResponse(r.to_dict(as_series=False))

# @router.get("/maps"/{atlas_id}/hic")
# def download_hic(atlas_id: str):
#     path = os.path.join(HIC_ROOT, f"{atlas_id}.hic")
#     if not os.path.isfile(path):
#         raise HTTPException(status_code=404, detail=f".hic file for {atlas_id} not found")
#     return FileResponse(
#         path,
#         media_type="application/octet-stream",
#         filename=f"{atlas_id}.hic"
#     )

# @router.get("/subcompartments/{atlas_id}")
# def download_subcompartment(atlas_id: str):
#     path = os.path.join(SUBCOMP_ROOT, f"{atlas_id}.bed")
#     if not os.path.isfile(path):
#         raise HTTPException(status_code=404, detail=f"Subcompartment file for {atlas_id} not found")
#     return FileResponse(
#         path,
#         media_type="text/tab-separated-values",
#         filename=f"{atlas_id}.bed"
#     )


## Q: what is better long or wide format to send over web?
## Answer: long format is more flexible and easier to work with in most cases, especially for downstream analysis. Wide format can be more compact for certain use cases but can be harder to manipulate. Given that we want to support both, we can implement the pivoting on the server side as an option.
## for hic comaprtmetn rank matrix?
## so wide format ib etter when then number of rows is very fixed across samples/
##does sending it matter? for json?
## if send json, how should it be recieved bby the user?

# @router.get("/subcompartments/query")
# def query_subcompartments(
#     chrom: str,
#     start: int,
#     end: int,
#     samples: str = Query(..., description="Comma-separated atlas IDs"),
#     resolution: Literal["10kbp", "50kbp"] = "50kbp",
#     format: Literal["long", "wide"] = "long"
# ):
#     # ---- Validate region size ----
#     if end <= start:
#         raise HTTPException(status_code=400, detail="end must be greater than start")

#     if (end - start) > MAX_REGION_SIZE:
#         raise HTTPException(
#             status_code=400,
#             detail=f"Region too large. Max allowed is {MAX_REGION_SIZE} bp"
#         )

#     sample_list = [s.strip() for s in samples.split(",") if s.strip()]
#     if not sample_list:
#         raise HTTPException(status_code=400, detail="No valid samples provided")

#     # ---- Fetch data ----
#     df = fetch_subcomp_long(
#         samples=sample_list,
#         chrom=chrom,
#         start=start,
#         end=end,
#         resolution=resolution,
#     )

#     if df.is_empty():
#         return []

#     # ---- Optional pivot ----
#     if format == "wide":
#         df = pivot_to_matrix(df)

#     # ---- Return JSON ----
#     return df.to_dicts()

# def _fetch_subcomp_long(sample_ids, chrom, start, end):
#     table = SUBCOMP_DATASET.to_table(
#         filter=(
#             ds.field("sample_id").isin(sample_ids) &
#             (ds.field("chrom") == chrom) &
#             (ds.field("start") < end) &
#             (ds.field("end") > start)
#         )
#     )
#     return table.to_pandas()  # convert to pandas first for Polars
