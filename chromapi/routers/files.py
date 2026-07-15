"""
File download endpoints for Hi-C maps and subcompartment tracks.

.mcool files are served via short-lived S3 presigned redirects.
Subcompartment BigBed files are served directly from local storage.
"""
from __future__ import annotations

import os
import re
import threading
from pathlib import Path

import boto3
import polars as pl
from fastapi import APIRouter, HTTPException
from fastapi.concurrency import run_in_threadpool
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


# Reuse a single S3 client across requests instead of building one per call.
_s3_client = None
_s3_client_lock = threading.Lock()

# Cached index of every .mcool object as (filename, key). Built once — fully
# paginated — on first use, so downloads never LIST the bucket per request.
_mcool_index: list[tuple[str, str]] | None = None
_mcool_index_lock = threading.Lock()


def get_s3_client():
    global _s3_client
    if _s3_client is None:
        with _s3_client_lock:
            if _s3_client is None:
                session = boto3.Session(profile_name=S3_PROFILE)
                _s3_client = session.client("s3", endpoint_url=S3_ENDPOINT)
    return _s3_client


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


def _list_all_mcool_objects(s3) -> list[tuple[str, str]]:
    """Every .mcool object across the known prefixes, fully paginated.

    Uses a paginator so nothing is missed past the first 1000 keys per prefix.
    """
    objects: list[tuple[str, str]] = []
    paginator = s3.get_paginator("list_objects_v2")
    for prefix in MCOOL_PREFIXES:
        for page in paginator.paginate(Bucket=S3_BUCKET, Prefix=prefix):
            for obj in page.get("Contents", []):
                key = obj["Key"]
                filename = os.path.basename(key)
                if filename.endswith(".mcool"):
                    objects.append((filename, key))
    return objects


def get_mcool_index(s3, *, refresh: bool = False) -> list[tuple[str, str]]:
    """Cached (filename, key) index of .mcool objects; built once, then reused."""
    global _mcool_index
    if _mcool_index is None or refresh:
        with _mcool_index_lock:
            if _mcool_index is None or refresh:
                _mcool_index = _list_all_mcool_objects(s3)
    return _mcool_index


def find_mcool_key(s3, atlas_entry: str) -> str:
    """Resolve an AtlasEntry to its .mcool S3 key from the cached index.

    Retries once with a fresh index (e.g. a newly uploaded file) before 404ing.
    """
    for filename, key in get_mcool_index(s3):
        if filename.startswith(atlas_entry):
            return key
    for filename, key in get_mcool_index(s3, refresh=True):
        if filename.startswith(atlas_entry):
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

    s3 = get_s3_client()

    # The Polars metadata lookup and the S3 index/LIST are blocking — run them
    # in a thread so they don't stall the event loop.
    atlas_entry = await run_in_threadpool(atlas_id_to_entry, atlas_id)
    key = await run_in_threadpool(find_mcool_key, s3, atlas_entry)

    # Presigning is a local signing operation (no network), so it's fine inline.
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
    # Validate before touching the filesystem — the id becomes part of a path.
    if not ATLAS_ID_RE.fullmatch(atlas_id):
        raise HTTPException(400, "Invalid AtlasID")

    root = Path(BIGBED_SUBCOMP_ROOT).resolve()
    path = (root / f"{atlas_id}.bb").resolve()

    # Defense in depth: the resolved path must stay inside the root directory.
    if not path.is_relative_to(root):
        raise HTTPException(400, "Invalid AtlasID")

    # is_file() is a blocking stat syscall — keep it off the event loop.
    if not await run_in_threadpool(path.is_file):
        raise HTTPException(
            status_code=404,
            detail=f"Subcompartment BigBed file for {atlas_id} not found",
        )

    # FileResponse streams asynchronously (chunked, non-blocking), so the event
    # loop stays free during the transfer.
    return FileResponse(
        path=path,
        media_type="application/octet-stream",
        filename=f"{atlas_id}.bb",
    )
