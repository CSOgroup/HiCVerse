from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse
from starlette.concurrency import run_in_threadpool
import os

from config import MCOOL_ROOT
from services import service_metadata as srvmeta

router = APIRouter()


@router.get("/maps")
async def list_maps():
    return await run_in_threadpool(srvmeta.list_maps_service)


@router.get("/maps/filter")
async def filter_maps(
    cell_type: str | None = Query(None),
    organ: str | None = Query(None),
    assay: str | None = Query(None),
    disease: str | None = Query(None),
):
    result = await run_in_threadpool(
        srvmeta.filter_maps_service,
        cell_type,
        organ,
        assay,
        disease,
    )
    return JSONResponse(result)


@router.get("/maps/fetch_meta")
async def fetch_metadata():
    return await run_in_threadpool(srvmeta.fetch_maps_metadata)

@router.get("/maps/{atlas_id}/mcool")
async def download_mcool(atlas_id: str):
    path = os.path.join(MCOOL_ROOT, f"{atlas_id}.mcool")

    if not os.path.isfile(path):
        raise HTTPException(
            status_code=404,
            detail=f".mcool file for {atlas_id} not found",
        )

    return FileResponse(
        path,
        media_type="application/octet-stream",
        filename=f"{atlas_id}.mcool",
    )
