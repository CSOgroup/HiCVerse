"""
Async chromosome-level export endpoints backed by Celery.

Clients POST a request, poll the status endpoint, then download the result
once the task reaches 'success'.
"""
from pathlib import Path
from celery.result import AsyncResult

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse

from worker import celery_app
from tasks import chromosome_export_task
from models.chrom import ChromosomeExportRequest
from core.security import require_export_key
from config import JOBS_DIR, CHR_EXPORT_LIMITS, PIXEL_EXPORT_LIMITS

JOBS_DIR = Path(JOBS_DIR)

router = APIRouter(tags=["exports"])


@router.get(
    "/limits",
    summary="Export sample limits (per resolution for both chromosome and pixel export)",
    description=(
        "The authoritative per-resolution sample caps the backend enforces. The UI "
        "reads these so its picker and hints never diverge from what exports accept."
    ),
)
def export_limits():
    return {
        "chromosome": CHR_EXPORT_LIMITS,      # {resolution: max samples}
        "pixel_export": PIXEL_EXPORT_LIMITS,  # {resolution: max samples}
    }


@router.post(
    "/chromosome",
    summary="Submit a chromosome contact-map export job",
    description=(
        "Queue an asynchronous Celery task to export all contacts for a given "
        "chromosome and sample set as a Parquet file. Returns a task_id that "
        "can be polled via GET /exports/chromosome/{task_id}. Requires an API key "
        "(X-API-Key header) when export gating is enabled; subject to a daily quota."
    ),
)
def export_chromosome(req: ChromosomeExportRequest, owner: str = Depends(require_export_key)):
    # Enforce the cap here rather than only inside the task. It is enforced in
    # services/chromosome_export.py too, but that runs on the worker — so an
    # over-cap request used to be accepted, queued, and fail asynchronously, and
    # the caller only found out by polling. The pixel export next door rejects the
    # same mistake with an immediate 400, and /exports/limits advertises this cap
    # as what the backend accepts. The task-side check stays as defence in depth.
    atlas_ids = sorted({a.strip() for a in req.atlas_ids if a and a.strip()})
    if not atlas_ids:
        raise HTTPException(400, "No samples selected.")

    max_samples = CHR_EXPORT_LIMITS.get(req.resolution)
    if max_samples is not None and len(atlas_ids) > max_samples:
        raise HTTPException(
            400,
            f"Too many samples for {req.resolution}. "
            f"Requested {len(atlas_ids)}, max allowed {max_samples}.",
        )

    task = chromosome_export_task.delay(req.model_dump())

    return {
        "task_id": task.id,
        "status": "queued",
    }

@router.get(
    "/chromosome/{task_id}",
    summary="Poll the status of an export job",
    description=(
        "Check the status of a previously submitted chromosome export task. "
        "Returns 'pending', 'started', 'success', or 'failure'. On success "
        "the response includes the export_id and a download_url."
    ),
)
def get_export_status(task_id: str):
    task = AsyncResult(task_id, app=celery_app)

    response = {
        "task_id": task_id,
        "status": task.status.lower(),
    }

    if task.successful():
        result = task.result

        response["result"] = {
            "export_id": result["export_id"],
            "n_rows": result["n_rows"],
            "n_samples": result["n_samples"],
            "file_name": result["file_name"],
            "download_url": f"/api/v1/exports/{result['export_id']}/download",
        }

    elif task.failed():
        response["error"] = str(task.result)
    return response


@router.get(
    "/{export_id}/download",
    summary="Download a completed export as Parquet",
    description=(
        "Stream the Parquet file produced by a successful export job. "
        "The export_id is returned in the status response once the task succeeds."
    ),
)
def download_export(export_id: str):
    matches = list(JOBS_DIR.glob(f"*_{export_id}.parquet"))

    if not matches:
        raise HTTPException(
            status_code=404,
            detail=f"No export found for export_id={export_id}",
        )

    path = matches[0]

    return FileResponse(
        path,
        media_type="application/octet-stream",
        filename=path.name,
    )
