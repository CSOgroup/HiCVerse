"""
File download endpoints for Hi-C maps.

.mcool files are served via short-lived S3 presigned redirects.
"""
from __future__ import annotations

import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import boto3
import polars as pl
from botocore.exceptions import ClientError
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import PlainTextResponse, RedirectResponse

from config import MANIFEST_URL_TTL_SECONDS, MAX_MANIFEST_FILES
from core.embargo import require_downloads_open
from services.common import filter_group_samples
from state import state

router = APIRouter(tags=["files"])

ATLAS_ID_RE = re.compile(r"^[A-Za-z0-9_.-]+$")

S3_BUCKET = os.environ.get("S3HV_BUCKET") or ""
S3_ENDPOINT = os.environ.get("S3HV_ENDPOINT") or ""
# `or`, not a .get() default: compose passes AWS_HV_PROFILE_R=${AWS_HV_PROFILE_R}, so a
# .env.prod without the line hands the container "", which .get() returns verbatim and
# boto3 rejects as a profile name. config.py already read it this way (so Polars kept
# working) while every download here returned 500 -- seen in production, Nov 2026.
S3_PROFILE = os.environ.get("AWS_HV_PROFILE_R") or "hicverse-r"

# Release 2 addresses .mcool objects by AtlasID: the key is `{prefix}{AtlasID}.mcool`
# and nothing has to be looked up to build it.
#
# Release 1 named them by AtlasEntry and scattered them across cold/mcool/{4DN,ENCODE,
# NCBI,other}/, so resolving one meant LISTing every prefix into a cached index and
# prefix-matching filenames against it. That index was ~1600 entries, the match was
# `filename.startswith(entry)`, and a manifest scanned it once per sample. Worse, it tied
# file access to a *curated* field: renaming a sample's AtlasEntry silently broke its
# download, with the 404 arriving nowhere near the edit that caused it.
#
# AtlasID never changes, so the key is stable, one flat prefix is enough (the source
# archive is a metadata column, not a directory), and existence is a HEAD rather than a
# bucket scan. AtlasEntry is still what the *user* sees — it is the download filename and
# a manifest field — it is just no longer how the object is found.
#
# The bucket mirrors the versioned database (2026-12-02): samples/maps/mcool/ holds the 1040
# release-2 .mcool (weight -> cis ICE), samples/compartments/calder/subcomp/domains/ the 1040
# subcompartment .bed.gz. (Formerly cold/v2/, removed.)
# `or`, not a get() default: docker-compose passes every declared variable, and an
# unset one arrives as the empty string — which get() happily returns instead of the
# default. That made the container look for "SCA00801.mcool" at the bucket root while
# every in-process test, with the variable simply absent, got the right prefix. Same
# trap config.py already sidesteps for SUB_PQ, for the same reason.
MCOOL_PREFIX = os.environ.get("MCOOL_PREFIX") or "samples/maps/mcool/"
# The key is prefix + AtlasID with nothing in between, so "samples/maps/mcool" (no slash) would
# address samples/maps/mcoolSCA00001.mcool and every download would 404. Normalise it.
MCOOL_PREFIX = MCOOL_PREFIX.rstrip("/") + "/"

# Calder subcompartment calls, one bgzipped BED per sample, addressed the same way.
# These are what the compartment endpoints serve as parquet — the .bed.gz is the same
# calls in the form a genome browser or bedtools will take.
SUBCOMP_PREFIX = os.environ.get("SUBCOMP_PREFIX") or "samples/compartments/calder/subcomp/domains/"
SUBCOMP_PREFIX = SUBCOMP_PREFIX.rstrip("/") + "/"   # same reason as MCOOL_PREFIX
SUBCOMP_SUFFIX = ".bed.gz"

# Bounded fan-out for the per-sample HEADs a manifest needs. Manifests are capped at
# MAX_MANIFEST_FILES, and these are metadata round trips, so a small pool covers it.
MCOOL_HEAD_WORKERS = int(os.environ.get("MCOOL_HEAD_WORKERS") or "16")


# Reuse a single S3 client across requests instead of building one per call.
_s3_client = None
_s3_client_lock = threading.Lock()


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


def mcool_key(atlas_id: str) -> str:
    """The S3 key for a sample's .mcool. Pure string work — no network, no listing."""
    return f"{MCOOL_PREFIX}{atlas_id}.mcool"


def subcomp_key(atlas_id: str) -> str:
    """The S3 key for a sample's Calder subcompartment BED."""
    return f"{SUBCOMP_PREFIX}{atlas_id}{SUBCOMP_SUFFIX}"


def object_exists(s3, key: str) -> bool:
    """True if the object is really there.

    Worth the round trip: presigning never fails, so without this a caller gets URLs
    that 404 hours later, and the "NOT AVAILABLE" list — the whole reason a short
    manifest is not silently short — would always be empty.
    """
    try:
        s3.head_object(Bucket=S3_BUCKET, Key=key)
        return True
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
            return False
        raise


def mcool_exists(s3, atlas_id: str) -> bool:
    return object_exists(s3, mcool_key(atlas_id))


def available_mcools(s3, atlas_ids: list[str]) -> set[str]:
    """The subset of `atlas_ids` whose .mcool exists, HEADed concurrently."""
    if not atlas_ids:
        return set()
    workers = max(1, min(MCOOL_HEAD_WORKERS, len(atlas_ids)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = pool.map(lambda a: (a, mcool_exists(s3, a)), atlas_ids)
        return {atlas_id for atlas_id, ok in results if ok}


def presign_object(s3, key: str, filename: str, expires_in: int) -> str:
    """Presigned GET whose Content-Disposition names the file for a reader.

    Objects are stored under the AtlasID, which is stable but says nothing.
    ResponseContentDisposition is signed alongside the rest of the request, so the
    server returns the descriptive name and `curl -OJ` or a browser saves that.
    """
    return s3.generate_presigned_url(
        ClientMethod="get_object",
        Params={
            "Bucket": S3_BUCKET,
            "Key": key,
            "ResponseContentDisposition": f'attachment; filename="{filename}"',
        },
        ExpiresIn=expires_in,
    )


def presign_mcool(s3, atlas_id: str, atlas_entry: str, expires_in: int) -> str:
    """Presigned GET whose Content-Disposition names the file after the AtlasEntry.

    The object is stored under the AtlasID, which is stable but says nothing to a reader.
    ResponseContentDisposition is signed alongside the rest of the request, so the server
    returns the descriptive name and `curl -OJ` / a browser saves
    "GSE...-mega_Primary_Healthy.mcool" rather than "SCA00001.mcool".
    """
    filename = f"{_safe_filename(atlas_entry) or atlas_id}.mcool"
    return presign_object(s3, mcool_key(atlas_id), filename, expires_in)


def _safe_filename(value: str) -> str:
    """AtlasEntry reduced to something safe to put in a Content-Disposition header.

    The header value is quoted, so a stray `"` would end it early and a newline would
    split the response — this is signed request material reaching a client verbatim.
    """
    return re.sub(r"[^A-Za-z0-9._-]+", "_", str(value or "")).strip("_")[:150]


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
        "Retrieve with:  xargs -n 1 curl -O -L < hicverse_files.txt\n\n"
        "403 while the download embargo is on (DOWNLOADS_EMBARGO)."
    ),
    dependencies=[Depends(require_downloads_open)],
)
async def mcool_manifest(
    samples: list[str] | None = Query(None, description="AtlasIDs; repeat the parameter"),
    AtlasCellLineage: str | None = Query(None),
    AtlasCellType: str | None = Query(None),
    AtlasTissue: str | None = Query(None),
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
                AtlasCellLineage, AtlasCellType, AtlasTissue,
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
        entries: dict[str, str] = {}   # AtlasID -> AtlasEntry, for the download name
        missing: list[str] = []
        for atlas_id in atlas_ids:
            try:
                entries[atlas_id] = atlas_id_to_entry(atlas_id)
            except HTTPException:
                missing.append(atlas_id)

        # One HEAD per sample, concurrently — no bucket listing. The key comes straight
        # from the AtlasID, so this only answers "is it uploaded yet", not "where is it".
        present = available_mcools(s3, list(entries))

        files = []
        for atlas_id, entry in entries.items():
            if atlas_id not in present:
                missing.append(atlas_id)
                continue
            files.append({
                "AtlasID": atlas_id,
                "AtlasEntry": entry,
                "filename": f"{_safe_filename(entry) or atlas_id}.mcool",
                "url": presign_mcool(s3, atlas_id, entry, MANIFEST_URL_TTL_SECONDS),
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
        "Returns 404 if the Atlas ID is unknown or no .mcool file is found, and 403 while "
        "the download embargo is on (DOWNLOADS_EMBARGO)."
    ),
    dependencies=[Depends(require_downloads_open)],
)
async def download_mcool(atlas_id: str):
    if not S3_BUCKET or not S3_ENDPOINT:
        raise HTTPException(503, "S3 file access is not configured on this instance")
    if not ATLAS_ID_RE.fullmatch(atlas_id):
        raise HTTPException(400, "Invalid AtlasID")

    s3 = get_s3_client()

    # The Polars metadata lookup and the HEAD are blocking — run them in a thread so they
    # don't stall the event loop. The AtlasEntry is only the download name now; the key
    # comes from the AtlasID.
    atlas_entry = await run_in_threadpool(atlas_id_to_entry, atlas_id)
    if not await run_in_threadpool(mcool_exists, s3, atlas_id):
        raise HTTPException(404, f".mcool file not available for {atlas_id}")

    # Presigning is a local signing operation (no network), so it's fine inline.
    url = presign_mcool(s3, atlas_id, atlas_entry, 3600)

    return RedirectResponse(url=url, status_code=302)



@router.get(
    "/{atlas_id}/subcomp",
    summary="Download Calder subcompartment calls for a given Atlas ID",
    description=(
        "Redirect to a 1-hour presigned URL for the sample's Calder subcompartment "
        "calls as a bgzipped BED. Same calls the /compartments endpoints serve as "
        "parquet, in the form a genome browser or bedtools will take. Returns 404 if "
        "the Atlas ID is unknown or the file has not been published, and 403 while the "
        "download embargo is on (DOWNLOADS_EMBARGO)."
    ),
    dependencies=[Depends(require_downloads_open)],
)
async def download_subcomp(atlas_id: str):
    if not S3_BUCKET or not S3_ENDPOINT:
        raise HTTPException(503, "S3 file access is not configured on this instance")
    if not ATLAS_ID_RE.fullmatch(atlas_id):
        raise HTTPException(400, "Invalid AtlasID")

    s3 = get_s3_client()

    # Same shape as the .mcool route: the AtlasEntry is the download name, the AtlasID
    # is the key. Resolving the entry first also validates the sample against the master,
    # so an unknown ID 404s before any S3 call.
    atlas_entry = await run_in_threadpool(atlas_id_to_entry, atlas_id)
    key = subcomp_key(atlas_id)
    if not await run_in_threadpool(object_exists, s3, key):
        raise HTTPException(404, f"Subcompartment calls not available for {atlas_id}")

    filename = f"{_safe_filename(atlas_entry) or atlas_id}_calder{SUBCOMP_SUFFIX}"
    return RedirectResponse(
        url=presign_object(s3, key, filename, 3600), status_code=302
    )


@router.get(
    "/attributes",
    summary=".mcool file manifest for every sample",
    description=(
        "One entry per AtlasID: chromosomes and their naming, resolutions, normalisations, where the "
        "`bins/weight` link points (ICE (cis) in the first release) and the file size. Served as stored in the "
        "release (`releases/<release>/metadata/file_attributes/hv_file_attributes_mcool.json`); join it to "
        "/metadata rows on AtlasID."
    ),
)
async def file_attributes():
    from fastapi.responses import Response
    from config import META_CACHE_DIR, META_URI
    from core import release_meta
    path = META_CACHE_DIR / "file_attributes/hv_file_attributes_mcool.json"
    if not META_URI or not path.exists():
        raise HTTPException(404, "No release file manifest configured on this deployment (META_URI).")
    return Response(content=path.read_bytes(), media_type="application/json",
                    headers={"Cache-Control": "public, max-age=3600",
                             "X-HiCVerse-Release": release_meta.STATUS.get("release") or ""})
