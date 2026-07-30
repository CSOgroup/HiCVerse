"""
Pixel / loop export — metadata-group selected, Parquet only.

Same logic as the chromosome export: a metadata **group** picks the samples. Two
input modes choose which pixels to pull:
  POST /region  →  JSON: group filters + chrom + start + end + resolution
  POST /loops   →  multipart: BEDPE loop list + group filters + chrom + resolution
Both queue a Celery job and stream results as Parquet:
  GET /{job_id}/status    →  poll until status == "success"
  GET /{job_id}/download  →  the Parquet file

Gated by require_export_key (web UI is same-origin exempt; external callers need a key
when EXPORT_API_KEYS is set). The group is hard-capped at MAX_PIXEL_EXPORT_SAMPLES.
"""
from pathlib import Path
import uuid

from celery.result import AsyncResult
from fastapi import APIRouter, Depends, UploadFile, File, Form, HTTPException
from fastapi.responses import FileResponse

from services.loop_input import read_and_validate_bedpe
from services.common import filter_group_samples
from tasks import pixel_loop_export_task, pixel_region_export_task
from worker import celery_app
from core.security import require_export_key
from config import JOBS_DIR, MAX_PIXEL_EXPORT_SAMPLES
from models.pixel_export import PixelRegionExportRequest

router = APIRouter()

JOBS_DIR = Path(JOBS_DIR)
JOBS_DIR.mkdir(parents=True, exist_ok=True)


def _resolve_group(
    AtlasCellLineage: str | None,
    AtlasCellType: str | None,
    AtlasOrgan: str | None,
    DiseaseType: str | None,
    CancerType: str | None,
    AtlasSampleType: str | None,
) -> list[str]:
    """Resolve metadata filters to AtlasIDs, capped hard at MAX_PIXEL_EXPORT_SAMPLES.

    filter_group_samples only down-samples above 600, so any result length above the
    cap reliably means the true match exceeds it — reject rather than silently trim.
    """
    samples = filter_group_samples(
        AtlasCellLineage, AtlasCellType, AtlasOrgan,
        DiseaseType, CancerType, AtlasSampleType,
    )
    if not samples:
        raise HTTPException(400, "No samples matched the metadata filters.")
    if len(samples) > MAX_PIXEL_EXPORT_SAMPLES:
        raise HTTPException(
            400,
            f"Group too large: {len(samples)} samples matched. "
            f"Max {MAX_PIXEL_EXPORT_SAMPLES} per export — narrow the filters.",
        )
    return samples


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
    summary="Export region pixels for a metadata-selected sample group (Parquet)",
    description=(
        "Select samples by metadata filters and export every pixel in a genomic region "
        "for that group as a Parquet file. Async: poll /status, then /download."
    ),
    dependencies=[Depends(require_export_key)],
)
def export_pixels_region(req: PixelRegionExportRequest):
    if req.start >= req.end:
        raise HTTPException(400, "start must be less than end")
    samples = _resolve_group(
        req.AtlasCellLineage, req.AtlasCellType, req.AtlasOrgan,
        req.DiseaseType, req.CancerType, req.AtlasSampleType,
    )
    job_id = str(uuid.uuid4())
    pixel_region_export_task.apply_async(
        args=[job_id, samples, req.chrom, req.start, req.end, req.resolution.value],
        task_id=job_id,
    )
    return _queued(job_id, len(samples))


@router.post(
    "/loops",
    summary="Export specific loops/pixels (BEDPE) for a metadata-selected group (Parquet)",
    description=(
        "Upload a BEDPE loop list (TSV, max 1000 loops) and select samples by metadata "
        "filters; export the contacts at those bin-pairs across the group as Parquet. "
        "Currently 10kbp resolution. Async: poll /status, then /download."
    ),
    dependencies=[Depends(require_export_key)],
)
async def export_pixels_loops(
    file: UploadFile = File(...),
    chrom: str = Form(...),
    resolution: str = Form("10kbp"),
    AtlasCellLineage: str | None = Form(None),
    AtlasCellType: str | None = Form(None),
    AtlasOrgan: str | None = Form(None),
    DiseaseType: str | None = Form(None),
    CancerType: str | None = Form(None),
    AtlasSampleType: str | None = Form(None),
):
    if resolution != "10kbp":
        raise HTTPException(400, "Loop export currently supports 10kbp only")

    samples = _resolve_group(
        AtlasCellLineage, AtlasCellType, AtlasOrgan,
        DiseaseType, CancerType, AtlasSampleType,
    )

    file_bytes = await file.read()
    if not file_bytes:
        raise HTTPException(400, "Uploaded file is empty")

    job_id = str(uuid.uuid4())
    job_dir = JOBS_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    input_path = job_dir / Path(file.filename or "loops.bedpe").name
    input_path.write_bytes(file_bytes)

    # Validate the BEDPE synchronously so a malformed file gets an immediate 400.
    try:
        read_and_validate_bedpe(path=input_path, chrom=chrom, max_loops=1000)
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(400, str(e))

    pixel_loop_export_task.apply_async(
        args=[job_id, str(input_path), samples, chrom, resolution],
        task_id=job_id,
    )
    return _queued(job_id, len(samples))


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
        response["error"] = str(task.result)
    return response


@router.get(
    "/{job_id}/download",
    summary="Download the pixel export as Parquet",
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
