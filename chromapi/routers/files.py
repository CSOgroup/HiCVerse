"""
File download endpoints for Hi-C maps.

.mcool files are served via short-lived S3 presigned redirects.
"""
from __future__ import annotations

import os
import re
import threading
from datetime import datetime, timedelta, timezone

import boto3
import polars as pl
from fastapi import APIRouter, HTTPException, Query
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import PlainTextResponse, RedirectResponse

from config import MANIFEST_URL_TTL_SECONDS, MAX_MANIFEST_FILES
from services.common import filter_group_samples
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


def resolve_mcool_keys(s3, entries: list[str]) -> dict[str, str]:
    """AtlasEntry -> S3 key, resolved in a single pass over the cached index.

    find_mcool_key() rescans the whole index per call, which is fine for one download but
    is O(samples x index) for a manifest — 300 samples against 1588 objects. This walks the
    index once and matches every requested entry against it.

    Entries with no matching object are simply absent from the result; the caller reports
    them rather than dropping them silently.
    """
    wanted = list(entries)
    found: dict[str, str] = {}

    def scan(index):
        for filename, key in index:
            for entry in wanted:
                if entry not in found and filename.startswith(entry):
                    found[entry] = key

    scan(get_mcool_index(s3))
    if len(found) < len(wanted):
        # One retry with a fresh index, matching the single-file path's behaviour for
        # objects uploaded since the cache was built.
        scan(get_mcool_index(s3, refresh=True))
    return found


@router.get(
    "/manifest",
    summary="Presigned download manifest for a set of .mcool files",
    description=(
        "Returns presigned URLs for every matching .mcool so a client can fetch them in "
        "parallel directly from object storage. Select either by repeating `samples`, or "
        "with the same metadata filters used elsewhere in the API.\n\n"
        "This exists instead of a server-side archive. The files are HDF5 and already "
        "compressed, so zipping them would cost full CPU for a few percent, and it would "
        "route every byte through the API host, which the single-file download "
        "deliberately avoids by redirecting to object storage.\n\n"
        "Retrieve with:  xargs -n 1 curl -O -L < hicverse_files.txt"
    ),
)
async def mcool_manifest(
    samples: list[str] | None = Query(None, description="AtlasIDs; repeat the parameter"),
    AtlasCellLineage: str | None = Query(None),
    AtlasCellType: str | None = Query(None),
    AtlasOrgan: str | None = Query(None),
    DiseaseType: str | None = Query(None),
    CancerType: str | None = Query(None),
    AtlasSampleType: str | None = Query(None),
    min_cis_contacts: float | None = Query(None, ge=0),
    format: str = Query("txt", pattern="^(txt|json)$"),
):
    if not S3_BUCKET or not S3_ENDPOINT:
        raise HTTPException(503, "S3 file access is not configured on this instance")

    if samples:
        for atlas_id in samples:
            if not ATLAS_ID_RE.fullmatch(atlas_id):
                raise HTTPException(400, f"Invalid AtlasID: {atlas_id}")
        atlas_ids = list(dict.fromkeys(samples))
    else:
        # max_samples=None: a manifest must not be quietly down-sampled. The cap below is
        # the real bound, and unlike a random subset it reports itself.
        atlas_ids = await run_in_threadpool(
            lambda: filter_group_samples(
                AtlasCellLineage, AtlasCellType, AtlasOrgan,
                DiseaseType, CancerType, AtlasSampleType,
                min_cis_contacts=min_cis_contacts,
                max_samples=None,
            )
        )

    if not atlas_ids:
        raise HTTPException(404, "No samples matched")

    if len(atlas_ids) > MAX_MANIFEST_FILES:
        raise HTTPException(
            400,
            f"Manifest too large: {len(atlas_ids)} samples (max {MAX_MANIFEST_FILES}). "
            "Narrow the filters, or request them in batches.",
        )

    s3 = get_s3_client()

    def build():
        entries: dict[str, str] = {}   # AtlasID -> AtlasEntry
        missing: list[str] = []
        for atlas_id in atlas_ids:
            try:
                entries[atlas_id] = atlas_id_to_entry(atlas_id)
            except HTTPException:
                missing.append(atlas_id)

        keys = resolve_mcool_keys(s3, list(entries.values()))

        files = []
        for atlas_id, entry in entries.items():
            key = keys.get(entry)
            if key is None:
                missing.append(atlas_id)
                continue
            files.append({
                "AtlasID": atlas_id,
                "filename": os.path.basename(key),
                "url": s3.generate_presigned_url(
                    ClientMethod="get_object",
                    Params={"Bucket": S3_BUCKET, "Key": key},
                    ExpiresIn=MANIFEST_URL_TTL_SECONDS,
                ),
            })
        return files, sorted(set(missing))

    files, missing = await run_in_threadpool(build)

    now = datetime.now(timezone.utc)
    expires = now + timedelta(seconds=MANIFEST_URL_TTL_SECONDS)

    if format == "json":
        return {
            "generated": now.isoformat(),
            "expires_at": expires.isoformat(),
            "count": len(files),
            "missing": missing,
            "files": files,
        }

    header = [
        "# hicVerse .mcool download manifest",
        f"# generated: {now.isoformat(timespec='seconds')}",
        f"# expires:   {expires.isoformat(timespec='seconds')}  (URLs stop working after this)",
        f"# files:     {len(files)}",
    ]
    # Named, not omitted: a manifest that is quietly short gives the user an incomplete
    # download and no reason to suspect one.
    if missing:
        header.append(f"# NOT AVAILABLE ({len(missing)}): {', '.join(missing)}")
    header += [
        "#",
        "# xargs -n 1 curl -O -L < hicverse_files.txt",
        "",
    ]
    body = [f["url"] for f in files]
    return PlainTextResponse("\n".join(header + body) + "\n")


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

