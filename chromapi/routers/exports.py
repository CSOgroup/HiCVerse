import json
from pathlib import Path
from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from models.chrom import ChromosomeExportRequest, ChromosomeExportResponse
from config import JOBS_DIR
from services.chromosome_export import chromosome_export_to_parquet

JOBS_DIR = Path(JOBS_DIR)
router = APIRouter(tags=["exports"])

@router.post("/chromosome", response_model=ChromosomeExportResponse)
def export_chromosome(req: ChromosomeExportRequest):
    result = chromosome_export_to_parquet(req)

    return ChromosomeExportResponse(
        export_id=result["export_id"],
        status="finished",
        n_rows=result["n_rows"],
        n_samples=result["n_samples"],
        file_name=result["file_name"],
        download_url=f"/exports/{result['export_id']}/download",
    )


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
