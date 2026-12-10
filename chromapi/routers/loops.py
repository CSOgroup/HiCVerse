"""
Pixel / loop export — group-selected (AtlasID list), Parquet only.

Same selection model as the chromosome export: an explicit AtlasID group picks the
samples. Two input modes choose which pixels to pull:
  POST /region  →  JSON: atlas_ids + chrom + start + end + resolution
  POST /loops   →  multipart: BEDPE loop list + atlas_ids + chrom + resolution
Both queue a Celery job and stream results as Parquet:
  GET /{job_id}/status    →  poll until status == "success"
  GET /{job_id}/download  →  the Parquet file

Gated by require_export_key (web UI is same-origin exempt; external callers need a key
when EXPORT_API_KEYS is set). The group is hard-capped at MAX_PIXEL_EXPORT_SAMPLES.
"""
import logging
from pathlib import Path
import shutil
import uuid

from celery.result import AsyncResult
from fastapi import APIRouter, Depends, UploadFile, File, Form, HTTPException, Request
from fastapi.responses import FileResponse

from core.embargo import require_exports_open
from services.loop_input import read_and_validate_bedpe
from services.common import ensure_state_loaded, validate_query_chrom
from state import state
from tasks import pixel_loop_export_task, pixel_region_export_task
from worker import celery_app
from core.security import require_export_key
from config import JOBS_DIR, MAX_BEDPE_BYTES, MAX_PIXEL_EXPORT_SAMPLES, PIXEL_EXPORT_LIMITS
from models.common import Resolution
from models.pixel_export import PixelRegionExportRequest

logger = logging.getLogger(__name__)

router = APIRouter()

JOBS_DIR = Path(JOBS_DIR)
JOBS_DIR.mkdir(parents=True, exist_ok=True)


def _validate_atlas_ids(atlas_ids: list[str], resolution: str) -> list[str]:
    """Clean, cap, and existence-check the selected AtlasID group.

    Empty -> 400; over the per-resolution PIXEL_EXPORT_LIMITS cap -> 400; unknown AtlasIDs -> 404.
    """
    cap = PIXEL_EXPORT_LIMITS.get(resolution, MAX_PIXEL_EXPORT_SAMPLES)
    ids = sorted({a.strip() for a in atlas_ids if a and a.strip()})
    if not ids:
        raise HTTPException(400, "No samples selected.")
    if len(ids) > cap:
        raise HTTPException(
            400,
            f"Too many samples: {len(ids)}. Max {cap} per export at {resolution} "
            "— narrow the selection or use a coarser resolution.",
        )
    ensure_state_loaded()
    if state.M_main is not None:
        known = set(state.M_main["AtlasID"].to_list())
        unknown = [a for a in ids if a not in known]
        if unknown:
            raise HTTPException(404, f"Unknown AtlasID values: {', '.join(unknown[:10])}")
    return ids


def _queued(job_id: str, n_samples: int) -> dict:
    return {
        "job_id": job_id,
        "status": "queued",
        "n_samples": n_samples,
        "status_url": f"/api/v1/exports/pixels/{job_id}/status",
        "download_url": f"/api/v1/exports/pixels/{job_id}/download",
    }


@router.post(
    "/region",
    summary="Export region pixels for a selected sample group (Parquet)",
    description=(
        "Export every pixel in a genomic region for the selected AtlasID group as a "
        "Parquet file. Async: poll /status, then /download."
    ),
    dependencies=[Depends(require_exports_open), Depends(require_export_key)],
)
def export_pixels_region(req: PixelRegionExportRequest):
    validate_query_chrom(req.chrom)
    if req.start >= req.end:
        raise HTTPException(400, "start must be less than end")
    atlas_ids = _validate_atlas_ids(req.atlas_ids, req.resolution)
    job_id = str(uuid.uuid4())
    pixel_region_export_task.apply_async(
        args=[job_id, atlas_ids, req.chrom, req.start, req.end, req.resolution],
        task_id=job_id,
    )
    return _queued(job_id, len(atlas_ids))


@router.post(
    "/loops",
    summary="Export specific loops/pixels (BEDPE) for a selected group (Parquet)",
    description=(
        "Upload a BEDPE loop list (TSV, max 1000 loops) and select an AtlasID group; "
        "export the contacts at those bin-pairs across the group as Parquet. Currently "
        "10kbp resolution. Async: poll /status, then /download."
    ),
    dependencies=[Depends(require_exports_open), Depends(require_export_key)],
)
async def export_pixels_loops(
    request: Request,
    file: UploadFile = File(...),
    chrom: str = Form(...),
    resolution: Resolution = Form("10kbp"),
    atlas_ids: list[str] = Form(...),
):
    # Resolution is validated to the shared enum (422 on anything else); loops are
    # only supported at 10kbp for now, so reject the other valid resolutions.
    if resolution != "10kbp":
        raise HTTPException(400, "Loop export currently supports 10kbp only")
    validate_query_chrom(chrom)

    ids = _validate_atlas_ids(atlas_ids, resolution)

    # Bound the upload before it is in memory. `await file.read()` pulls the whole
    # multipart body into RAM, and nothing else in the stack limits body size — not
    # Traefik, not nginx (it only serves the SPA), not uvicorn. A BEDPE of MAX_LOOPS
    # lines is a few hundred kB; MAX_BEDPE_BYTES leaves generous headroom while making
    # a multi-GB POST a 413 instead of a resident-memory spike.
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_BEDPE_BYTES:
        raise HTTPException(413, f"Uploaded file too large (max {MAX_BEDPE_BYTES // 1_000_000} MB).")

    # Content-Length is a claim, not a guarantee (and is absent under chunked transfer),
    # so read with a hard ceiling rather than trusting it.
    file_bytes = await file.read(MAX_BEDPE_BYTES + 1)
    if len(file_bytes) > MAX_BEDPE_BYTES:
        raise HTTPException(413, f"Uploaded file too large (max {MAX_BEDPE_BYTES // 1_000_000} MB).")
    if not file_bytes:
        raise HTTPException(400, "Uploaded file is empty")

    job_id = str(uuid.uuid4())
    job_dir = JOBS_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    input_path = job_dir / Path(file.filename or "loops.bedpe").name
    input_path.write_bytes(file_bytes)

    # Validate the BEDPE synchronously so a malformed file gets an immediate 400.
    # On failure the job directory is removed: the upload is written before validation
    # runs, so every rejected file used to be left on disk forever with no job to
    # reference it and nothing to clean it up.
    try:
        read_and_validate_bedpe(path=input_path, chrom=chrom, max_loops=1000)
    except HTTPException:
        shutil.rmtree(job_dir, ignore_errors=True)
        raise
    except ValueError as e:
        # read_and_validate_bedpe raises HTTPException with its own authored messages
        # (handled above) — a ValueError here comes from the Polars CSV parse, so its
        # text echoes the uploaded file's contents and the temp path back to the caller.
        # Still a 400, because the caller's file is genuinely at fault.
        shutil.rmtree(job_dir, ignore_errors=True)
        logger.info("BEDPE parse failed for job %s: %s", job_id, e)
        raise HTTPException(400, "Could not parse the uploaded file as tab-separated BEDPE.")

    pixel_loop_export_task.apply_async(
        args=[job_id, str(input_path), ids, chrom, resolution],
        task_id=job_id,
    )
    return _queued(job_id, len(ids))


@router.get(
    "/{job_id}/status",
    summary="Poll the status of a pixel export job",
)
def get_pixel_export_status(job_id: str):
    task = AsyncResult(job_id, app=celery_app)
    response: dict = {"job_id": job_id, "status": task.status.lower()}
    if task.successful():
        response["result"] = {
            **task.result,
            "download_url": f"/api/v1/exports/pixels/{job_id}/download",
        }
    elif task.failed():
        # See the note in routers/exports.py — the worker's exception text names paths.
        logger.error("pixel export %s failed: %s", job_id, task.result)
        response["error"] = "Export failed. The error has been logged."
    return response


@router.get(
    "/{job_id}/download",
    summary="Download the pixel export as Parquet",
    dependencies=[Depends(require_exports_open)],
)
def download_pixel_export(job_id: str):
    path = JOBS_DIR / job_id / "pixels.parquet"
    if not path.exists():
        raise HTTPException(404, "No export found for this job (not finished or expired).")
    return FileResponse(
        path,
        media_type="application/octet-stream",
        filename=f"pixels_{job_id}.parquet",
    )
