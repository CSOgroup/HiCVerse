"""
File handling endpoints for the Atlas API.
# REMINDER: Keep in mind that the mcool are symlinked and they need to be relative since we mount atlas_hic_public. Fix once we move atlas to th hicVerse bucket.
"""
import os
from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from config import MCOOL_ROOT

router = APIRouter(tags=["files"])
@router.get("/{atlas_id}/mcool",
            summary="Download .mcool file for a given Atlas ID.",
            description="Download the .mcool file corresponding to the specified Atlas ID. The .mcool file contains the Hi-C contact matrix data for the map associated with the Atlas ID. If the .mcool file is not found for the given Atlas ID, a 404 error is returned."
)
async def download_mcool(atlas_id: str):
    path = os.path.join(MCOOL_ROOT, f"{atlas_id}.mcool")

    if not os.path.isfile(path):
        raise HTTPException(404, f".mcool file for {atlas_id} not found")

    return FileResponse(
        path,
        media_type="application/octet-stream",
        filename=f"{atlas_id}.mcool",
    )

# @router.get("/{atlas_id}/hic")
# async def download_hic(atlas_id: str):
#     path = os.path.join(HIC_ROOT, f"{atlas_id}.hic")

#     if not os.path.isfile(path):
#         raise HTTPException(404, f".hic file for {atlas_id} not found")

#     return FileResponse(
#         path,
#         media_type="application/octet-stream",
#         filename=f"{atlas_id}.hic",
#     )
