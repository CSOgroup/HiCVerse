"""
File download endpoints for Hi-C maps and subcompartment tracks.

.mcool files are served via short-lived S3 presigned redirects.
Subcompartment BigBed files are served directly from local storage.
"""
import os
import re
from pathlib import Path

import boto3
import polars as pl
from fastapi import APIRouter, HTTPException
from fastapi.responses import RedirectResponse, FileResponse

from config import BIGBED_SUBCOMP_ROOT
from state import state

router = APIRouter(tags=["files"])

ATLAS_ID_RE = re.compile(r"^[A-Za-z0-9_.-]+$")

S3_BUCKET = os.environ.get("S3HV_BUCKET", "")
S3_ENDPOINT = os.environ.get("S3HV_ENDPOINT", "")
S3_PROFILE = os.environ.get("AWS_HV_PROFILE_R", "hicverse-r")

MCOOL_PREFIXES = [
    "cold/mcool/4DN/",
    "cold/mcool/ENCODE/",
    "cold/mcool/NCBI/",
    "cold/mcool/other/",
]


def get_s3_client():
    session = boto3.Session(profile_name=S3_PROFILE)
    return session.client("s3", endpoint_url=S3_ENDPOINT)


def atlas_id_to_entry(atlas_id: str) -> str:
    if state.M_main is None:
        state.load()

    row = (
        state.M_main
        .filter(pl.col("AtlasID") == atlas_id)
        .select("AtlasEntry")
    )

    if row.height == 0:
        raise HTTPException(404, f"Unknown AtlasID: {atlas_id}")

    atlas_entry = row["AtlasEntry"][0]

    if atlas_entry is None or str(atlas_entry).strip() == "":
        raise HTTPException(404, f"No AtlasEntry found for {atlas_id}")

    return str(atlas_entry).strip()


def find_mcool_key(s3, atlas_entry: str) -> str:
    for prefix in MCOOL_PREFIXES:
        resp = s3.list_objects_v2(
            Bucket=S3_BUCKET,
            Prefix=prefix,
            MaxKeys=1000,
        )

        for obj in resp.get("Contents", []):
            key = obj["Key"]
            filename = os.path.basename(key)

            if filename.endswith(".mcool") and filename.startswith(atlas_entry):
                return key

    raise HTTPException(
        status_code=404,
        detail=f".mcool file not available for {atlas_entry}",
    )


@router.get(
    "/{atlas_id}/mcool",
    summary="Download .mcool file for a given Atlas ID",
    description=(
        "Resolve the Atlas ID to its corresponding .mcool file on S3, "
        "generate a 1-hour presigned URL, and redirect the client to it. "
        "Returns 404 if the Atlas ID is unknown or no .mcool file is found."
    ),
)
async def download_mcool(atlas_id: str):
    if not S3_BUCKET or not S3_ENDPOINT:
        raise HTTPException(503, "S3 file access is not configured on this instance")
    if not ATLAS_ID_RE.fullmatch(atlas_id):
        raise HTTPException(400, "Invalid AtlasID")

    atlas_entry = atlas_id_to_entry(atlas_id)
    s3 = get_s3_client()
    key = find_mcool_key(s3, atlas_entry)

    url = s3.generate_presigned_url(
        ClientMethod="get_object",
        Params={
            "Bucket": S3_BUCKET,
            "Key": key,
        },
        ExpiresIn=3600,
    )

    return RedirectResponse(url=url, status_code=302)


@router.get(
    "/{atlas_id}/subcompartments.bb",
    summary="Download subcompartment BigBed file for a given Atlas ID",
    description=(
        "Return the subcompartment annotation BigBed (.bb) file for the given "
        "Atlas ID from local storage. Returns 404 if no file is found."
    ),
)
async def download_subcomp_bigbed(atlas_id: str):

    path = Path(BIGBED_SUBCOMP_ROOT) / f"{atlas_id}.bb"

    if not path.is_file():
        raise HTTPException(
            status_code=404,
            detail=f"Subcompartment BigBed file for {atlas_id} not found",
        )

    return FileResponse(
        path=path,
        media_type="application/octet-stream",
        filename=f"{atlas_id}.bb",
    )
