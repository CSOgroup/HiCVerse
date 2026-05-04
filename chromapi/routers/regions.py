"""
API endpoints for querying genomic region contact interactions and local Hi-C neighborhoods.
"""
from typing import Union, List, Literal, Callable, Any
from fastapi import APIRouter, HTTPException, Query
from starlette.concurrency import run_in_threadpool

from core.limits import light_semaphore, heavy_semaphore
from utils.parsing import normalize_region_params
from services.region import query_region_contacts
from services import pixel_interactions as pixel_service
from models.pixels import PixelNeighborhoodRequest
from models.contacts import ContactRecord

router = APIRouter(tags=["regions"])

async def run_guarded(semaphore, func: Callable[..., Any], *args, **kwargs):
    if not semaphore.acquire(blocking=False):
        raise HTTPException(
            status_code=503,
            detail="Too many concurrent queries. Try again later.",
        )

    try:
        return await run_in_threadpool(func, *args, **kwargs)
    finally:
        semaphore.release()


@router.get(
    "/regionSlice",
    summary="Query contact interactions for a genomic region",
    description="Fetch contact interaction data for a genomic region across one or more samples.",
)
async def region_query(
    chrom: str,
    start: Union[int, float, str],
    end: Union[int, float, str],
    samples: Union[str, List[str]] = Query(...),
    resolution: Literal["10kbp", "50kbp", "100kbp"] = Query("10kbp"),
    format: Literal["long", "wide"] = Query("long"),
):
    try:
        params = normalize_region_params(start, end, samples)

        result = await run_guarded(
            heavy_semaphore,
            query_region_contacts,
            chrom,
            params["start"],
            params["end"],
            params["samples"],
            resolution,
            format,
        )

        if result.is_empty():
            raise HTTPException(404, "No data found for the given query.")

        return result.to_dicts()

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(500, f"Internal error: {str(e)}")


@router.post(
    "/pixels/neighborhood",
    response_model=list[ContactRecord],
    summary="Query local Hi-C neighborhood around one genomic anchor",
    description=(
        "Resolve a genomic anchor to a Hi-C bin at the selected resolution, "
        "then return cis contacts involving that bin within max_bin_distance."
    ),
)
async def pixel_neighborhood_query(request: PixelNeighborhoodRequest):
    MAX_BIN_DISTANCE = 1_000_000

    if request.max_bin_distance > MAX_BIN_DISTANCE:
        raise HTTPException(
            400,
            f"max_bin_distance too large, max {MAX_BIN_DISTANCE}",
        )

    try:
        result = await run_guarded(
            light_semaphore,
            pixel_service.query_pixel_neighborhood,
            anchor=request.anchor,
            samples=request.samples,
            resolution=request.resolution,
            max_bin_distance=request.max_bin_distance,
        )

        if result.is_empty():
            raise HTTPException(
                404,
                "No contacts found for the given pixel neighborhood query.",
            )

        return result.to_dicts()

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(500, f"Internal error: {str(e)}")
