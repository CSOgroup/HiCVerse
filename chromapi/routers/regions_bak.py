from typing import Union, List, Literal
from fastapi import APIRouter, HTTPException, Query
from starlette.concurrency import run_in_threadpool

from utils.parsing import normalize_region_params
from services.region import query_region_contacts
from services import pixel_interactions as pixel_service
from models.pixels import PixelNeighborhoodRequest
from models.contacts import ContactRecord

router = APIRouter(tags=["regions"])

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

        result = await run_in_threadpool(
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
    try:
        result = await run_in_threadpool(
            pixel_service.query_pixel_neighborhood,
            anchor=request.anchor,
            samples=request.samples,
            resolution=request.resolution,
            max_bin_distance=request.max_bin_distance,
        )

        if result.is_empty():
            raise HTTPException(404, "No contacts found for the given pixel neighborhood query.")

        return result.to_dicts()

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(500, f"Internal error: {str(e)}")

    # old
# from typing import Union, List, Literal
# from fastapi import APIRouter, HTTPException, Query

# from utils.parsing import normalize_region_params
# from services.region import query_region_contacts
# from services.pixel_interactions import 


# from starlette.concurrency import run_in_threadpool

# router = APIRouter(tags=["regions"])

# @router.get(
#     "/regionSlice",
#     summary="Query contact interactions for a genomic region",
#     description=(
#         "Fetches contact interaction data for a specified genomic region across "
#         "one or more samples. Supports flexible input formats and returns either "
#         "long or wide tabular data."
#     ),
# )
# async def region_query(
#     chrom: str,
#     start: Union[int, float, str],
#     end: Union[int, float, str],
#     samples: Union[str, List[str]] = Query(
#         ...,
#         description="Sample ID(s). Can be a single string or list of strings.",
#     ),
#     resolution: Literal["10kbp", "50kbp", "100kbp"] = Query(
#         "10kbp",
#         description="Resolution of genomic bins.",
#     ),
#     format: Literal["long", "wide"] = Query(
#         "long",
#         description="Output format.",
#     ),
# ):
#     try:
#         # Normalize inputs (safe to run in main thread if lightweight)
#         params = normalize_region_params(start, end, samples)

#         # Run blocking service in threadpool
#         result = await run_in_threadpool(
#             query_region_contacts,
#             chrom,
#             params["start"],
#             params["end"],
#             params["samples"],
#             resolution,
#             format,
#         )

#         if result.is_empty():
#             raise HTTPException(
#                 status_code=404,
#                 detail="No data found for the given query."
#             )

#         return result.to_dicts()

#     except HTTPException:
#         raise
#     except Exception as e:
#         raise HTTPException(
#             status_code=500,
#             detail=f"Internal error: {str(e)}"
#         )
