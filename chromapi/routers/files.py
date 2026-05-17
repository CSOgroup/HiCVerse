"""
File handling endpoints for the Atlas API.
"""
import os
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from config import MCOOL_ROOT, BIGBED_SUBCOMP_ROOT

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
############################################################################
#################### Subcompartment file endpoint ##########################
############################################################################

# def find_subcomp_bigbed(atlas_id: str) -> Path:
#     root = Path(BIGBED_SUBCOMP_ROOT).resolve()

#     if not root.exists():
#         raise HTTPException(
#             status_code=500,
#             detail=f"Subcompartment BigBed directory does not exist: {root}"
#         )

#     candidates = [
#         root / f"{atlas_id}.bb",
#         root / f"{atlas_id}.bigBed",
#         root / f"{atlas_id}_subcompartments.bb",
#         root / f"{atlas_id}.subcompartments.bb",
#     ]

#     for path in candidates:
#         if path.is_file():
#             return path.resolve()

#     wildcard_matches = list(root.glob(f"{atlas_id}*.bb"))

#     if wildcard_matches:
#         return wildcard_matches[0].resolve()

#     raise HTTPException(
#         status_code=404,
#         detail=f"Subcompartment BigBed file for {atlas_id} not found"
#     )

# @router.get(
#     "/{atlas_id}/subcompartments.bb",
#     summary="Serve subcompartment BigBed file for IGV.",
# )
# async def get_subcompartment_bigbed(atlas_id: str):
#     path = find_subcomp_bigbed(atlas_id)

#     root = Path(BIGBED_SUBCOMP_ROOT).resolve()

#     if root not in path.parents:
#         raise HTTPException(status_code=400, detail="Invalid file path")

#     return FileResponse(
#         path,
#         media_type="application/octet-stream",
#         filename=path.name,
#     )

@router.get("/{atlas_id}/subcompartments.bb",
            summary="Download subcompartment BigBed file for a given Atlas ID."
)
async def download_subcomp_bigbed(atlas_id: str):
    path = os.path.join(BIGBED_SUBCOMP_ROOT, f"{atlas_id}.bb")

    if not os.path.isfile(path):
        raise HTTPException(404, f"Subcompartment BigBed file for {atlas_id} not found")
    return FileResponse(
        path,
        media_type="application/octet-stream",
        filename=f"{atlas_id}.bb",
    )
    
