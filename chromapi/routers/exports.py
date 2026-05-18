from pathlib import Path

from celery.result import AsyncResult

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from worker import celery_app
from tasks import chromosome_export_task
from models.chrom import ChromosomeExportRequest
from config import JOBS_DIR

JOBS_DIR = Path(JOBS_DIR)

router = APIRouter(tags=["exports"])


@router.post("/chromosome")
def export_chromosome(req: ChromosomeExportRequest):
    task = chromosome_export_task.delay(req.model_dump())

    return {
        "task_id": task.id,
        "status": "queued",
    }


@router.get("/chromosome/{task_id}")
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
            "download_url": f"/exports/{result['export_id']}/download",
        }

    elif task.failed():
        response["error"] = str(task.result)

    return response


@router.get("/{export_id}/download")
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
