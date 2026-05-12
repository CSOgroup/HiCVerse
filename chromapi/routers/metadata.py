from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from services import metadata as meta

router = APIRouter(tags=["metadata"])


@router.get("")
async def list_maps():
    return await run_in_threadpool(meta.list_maps_service)


@router.get("/filter")
async def filter_maps(
    cell_type: str | None = Query(None),
    organ: str | None = Query(None),
    assay: str | None = Query(None),
    disease: str | None = Query(None),
):
    result = await run_in_threadpool(
        meta.filter_maps_service,
        cell_type,
        organ,
        assay,
        disease,
    )
    return JSONResponse(result)


@router.get(
    "/fetch_meta",
    summary="Fetch master metadata table.",
    description=(
        "Fetch the master metadata table containing information about all "
        "available maps. This includes details such as Atlas ID, cell type, "
        "organ, assay, and disease status. The metadata is returned as a JSON "
        "array of objects, where each object represents a map and its "
        "associated metadata fields."
    ),
)
async def fetch_metadata():
    return await run_in_threadpool(meta.fetch_maps_metadata)

# import os
# from fastapi import APIRouter, HTTPException, Query
# from fastapi.responses import FileResponse, JSONResponse
# from starlette.concurrency import run_in_threadpool

# from config import MCOOL_ROOT
# from services import metadata as meta

# router = APIRouter(tags=["metadata"])

# @router.get("")
# async def list_maps():
#     return await run_in_threadpool(meta.list_maps_service)

# @router.get("/filter")
# async def filter_maps(
#     cell_type: str | None = Query(None),
#     organ: str | None = Query(None),
#     assay: str | None = Query(None),
#     disease: str | None = Query(None),
# ):
#     result = await run_in_threadpool(
#         meta.filter_maps_service,
#         cell_type,
#         organ,
#         assay,
#         disease,
#     )
#     return JSONResponse(result)

# @router.get("/fetch_meta",
#             summary="Fetch master metadata table.",
#             description="Fetch the master metadata table containing information about all available maps. This includes details such as Atlas ID, cell type, organ, assay, and disease status. The metadata is returned as a JSON array of objects, where each object represents a map and its associated metadata fields."
# )
# async def fetch_metadata():
#     return await run_in_threadpool(meta.fetch_maps_metadata)
