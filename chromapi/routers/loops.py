"""
API endpoints for annotating loops from user-uploaded BEDPE files.
Currently only supports chr1 and 10kbp resolution.

Annotation jobs are processed asynchronously via Celery:
  POST /annotate  →  queues a job, returns job_id immediately
  GET  /{job_id}/status  →  poll until status == "success"
  GET  /{job_id}/download/tsv|parquet  →  download results
"""
from pathlib import Path
import uuid

from celery.result import AsyncResult
from fastapi import APIRouter, Depends, UploadFile, File, Form, HTTPException
from fastapi.responses import FileResponse

from services.loop_input import read_and_validate_bedpe
from tasks import loop_annotation_task
from worker import celery_app
from core.security import require_export_key
from config import JOBS_DIR

router = APIRouter()

JOBS_DIR = Path(JOBS_DIR)
JOBS_DIR.mkdir(parents=True, exist_ok=True)


@router.post(
    "/annotate",
    summary="Submit a pixel-export job (BEDPE loop / pixel list)",
    description=(
        "Upload a BEDPE-formatted loop file (TSV, max 1000 loops). "
        "The file is validated immediately and the annotation is queued as a "
        "background Celery task. Poll GET /{job_id}/status until status is "
        "'success', then download results via the download endpoints. "
        "Currently limited to chr1 at 10kbp resolution."
    ),
)
async def annotate_loops_bedpe(
    file: UploadFile = File(...),
    chrom: str = Form(...),
    resolution: str = Form("10kbp"),
    owner: str = Depends(require_export_key),
):
    if chrom != "chr1":
        raise HTTPException(status_code=400, detail="Currently only chr1 is supported")
    if resolution != "10kbp":
        raise HTTPException(status_code=400, detail="Currently only 10kbp is supported")

    file_bytes = await file.read()
    if not file_bytes:
        raise HTTPException(status_code=400, detail="Uploaded file is empty")

    filename = Path(file.filename or "loops.tsv").name
    job_id = str(uuid.uuid4())
    job_dir = JOBS_DIR / job_id
    chunk_dir = job_dir / "chunks"
    output_dir = job_dir / "outputs"

    job_dir.mkdir(parents=True, exist_ok=True)
    chunk_dir.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)

    input_path = job_dir / filename
    with open(input_path, "wb") as f:
        f.write(file_bytes)

    # Validate BEDPE format synchronously so malformed files get an immediate 400
    try:
        read_and_validate_bedpe(path=input_path, chrom=chrom, max_loops=1000)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise

    loop_annotation_task.apply_async(
        args=[job_id, str(input_path), chrom, resolution],
        task_id=job_id,
    )

    return {
        "job_id": job_id,
        "status": "queued",
        "status_url": f"/api/v1/exports/pixels/{job_id}/status",
        "download_tsv_gz": f"/api/v1/exports/pixels/{job_id}/download/tsv",
        "download_parquet": f"/api/v1/exports/pixels/{job_id}/download/parquet",
        "summary_url": f"/api/v1/exports/pixels/{job_id}/summary",
    }


@router.get(
    "/{job_id}/status",
    summary="Poll the status of a loop annotation job",
    description=(
        "Check whether a loop annotation job is queued, running, or finished. "
        "On success the response includes n_chunks, n_rows_total, and download URLs. "
        "On failure the response includes an error message."
    ),
)
def get_loop_status(job_id: str):
    task = AsyncResult(job_id, app=celery_app)

    response: dict = {
        "job_id": job_id,
        "status": task.status.lower(),
    }

    if task.successful():
        result = task.result
        response["result"] = {
            **result,
            "download_tsv_gz": f"/api/v1/exports/pixels/{job_id}/download/tsv",
            "download_parquet": f"/api/v1/exports/pixels/{job_id}/download/parquet",
            "summary_url": f"/api/v1/exports/pixels/{job_id}/summary",
        }
    elif task.failed():
        response["error"] = str(task.result)

    return response

@router.get(
    "/{job_id}/summary",
    summary="Download annotation job summary",
    description="Return the JSON summary for a completed loop annotation job, including per-chunk row counts.",
)
def download_summary(job_id: str):
    path = JOBS_DIR / job_id / "outputs" / "summary.json"
    if not path.exists():
        raise HTTPException(status_code=404, detail="Summary not found")
    return FileResponse(path, filename="summary.json")


@router.get(
    "/{job_id}/download/tsv",
    summary="Download annotated loops as gzipped TSV",
    description="Stream the annotated loop file as a gzip-compressed TSV for a completed annotation job.",
)
def download_tsv(job_id: str):
    path = JOBS_DIR / job_id / "outputs" / "annotated_loops.tsv.gz"
    if not path.exists():
        raise HTTPException(status_code=404, detail="TSV output not found")
    return FileResponse(path, filename="annotated_loops.tsv.gz")


@router.get(
    "/{job_id}/download/parquet",
    summary="Download annotated loops as Parquet",
    description="Stream the annotated loop file as a Parquet file for a completed annotation job.",
)
def download_parquet(job_id: str):
    path = JOBS_DIR / job_id / "outputs" / "annotated_loops.parquet"
    if not path.exists():
        raise HTTPException(status_code=404, detail="Parquet output not found")
    return FileResponse(path, filename="annotated_loops.parquet")

