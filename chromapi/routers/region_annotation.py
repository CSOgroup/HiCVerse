"""
Your regions — annotate a BED against the 3D domains of every selected map.

  POST /                   multipart: a BED (plain or gzip) + a cohort (metadata filters, or atlas_ids)
  GET  /{job_id}/status    poll until status == "success"; the result carries a summary for charts
  GET  /{job_id}/download  the table, Parquet (default) or ?format=tsv

Per region, overall and per lineage: the share of maps in A / B and in each CALDER sub-compartment, and the
share of maps in which the region lies mostly inside a TAD. Only aggregates over maps are returned; with the
download embargo on, a group needs REGIONS_MIN_GROUP maps (see services/region_annotation.py).

Off unless REGIONS_ENABLED is set (404 otherwise; the web app shows the section as "coming soon").
"""
import json
import logging
import uuid
from pathlib import Path
from typing import Literal

from celery.result import AsyncResult
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response

import config
from core.embargo import require_exports_open
from core.security import require_export_key
from services.common import ensure_state_loaded, filter_group_samples
from services.region_annotation import RegionInputError, read_bed, to_tsv
from state import state
from tasks import region_annotation_task
from worker import celery_app

logger = logging.getLogger(__name__)
router = APIRouter()


def require_regions_enabled() -> None:
    if not config.REGIONS_ENABLED:
        raise HTTPException(404, "Region annotation is not available yet on this deployment.")


def _job_dir(job_id: str) -> Path:
    try:
        uuid.UUID(job_id)
    except ValueError:
        raise HTTPException(404, "Unknown job.")
    return Path(config.JOBS_DIR) / job_id


@router.post(
    "",
    summary="Annotate your regions (BED) against the domains of a cohort of maps",
    description=(
        "Upload a BED (chrom, start, end[, name]; plain or gzip; up to REGIONS_MAX regions of at most "
        "REGIONS_MAX_WIDTH bp) and choose a cohort with metadata filters or an explicit atlas_ids list. "
        "Returns, per region and per lineage, the share of maps in A/B and in each CALDER sub-compartment, "
        "and the share of maps in which the region lies mostly inside a TAD. Async: poll /status, then /download."
    ),
    dependencies=[Depends(require_regions_enabled), Depends(require_exports_open), Depends(require_export_key)],
)
async def annotate_regions(
    request: Request,
    file: UploadFile = File(...),
    AtlasCellLineage: str | None = Form(None),
    AtlasCellType: str | None = Form(None),
    AtlasTissue: str | None = Form(None),
    DiseaseType: str | None = Form(None),
    CancerType: str | None = Form(None),
    AtlasSampleType: str | None = Form(None),
    min_cis_contacts: float | None = Form(None),
    atlas_ids: list[str] | None = Form(None),
):
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > config.MAX_BED_BYTES:
        raise HTTPException(413, f"Uploaded file too large (max {config.MAX_BED_BYTES // 1_000_000} MB).")
    data = await file.read(config.MAX_BED_BYTES + 1)
    if len(data) > config.MAX_BED_BYTES:
        raise HTTPException(413, f"Uploaded file too large (max {config.MAX_BED_BYTES // 1_000_000} MB).")
    if not data:
        raise HTTPException(400, "Uploaded file is empty.")
    try:
        _, notes = read_bed(data, config.REGIONS_MAX, config.REGIONS_MAX_WIDTH)   # immediate 400 on a bad file
    except RegionInputError as e:
        raise HTTPException(400, str(e))

    ensure_state_loaded()
    if atlas_ids:
        known = set(state.M_main["AtlasID"].to_list())
        ids = sorted({a.strip() for a in atlas_ids if a and a.strip()})
        unknown = [a for a in ids if a not in known]
        if unknown:
            raise HTTPException(404, f"Unknown AtlasID values: {', '.join(unknown[:10])}")
    else:
        ids = filter_group_samples(AtlasCellLineage=AtlasCellLineage, AtlasCellType=AtlasCellType,
                                   AtlasTissue=AtlasTissue, DiseaseType=DiseaseType, CancerType=CancerType,
                                   AtlasSampleType=AtlasSampleType, min_cis_contacts=min_cis_contacts,
                                   max_samples=None)
    min_group = config.REGIONS_MIN_GROUP if config.DOWNLOADS_EMBARGO else 1
    if len(ids) < min_group:
        raise HTTPException(400, f"The cohort has {len(ids)} map{'' if len(ids) == 1 else 's'}; at least {min_group} are needed "
                                 "while per-map data is held back until publication.")
    if not ids:
        raise HTTPException(400, "No maps match the selection.")

    job_id = str(uuid.uuid4())
    job_dir = Path(config.JOBS_DIR) / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    input_path = job_dir / "regions.bed"
    input_path.write_bytes(data)
    region_annotation_task.apply_async(args=[job_id, str(input_path), ids, min_group], task_id=job_id)
    return {"job_id": job_id, "status": "queued", "n_maps": len(ids), "n_regions": notes["n_regions"],
            "skipped_other_chromosomes": notes["skipped_other_chromosomes"],
            "status_url": f"/api/v1/exports/regions/{job_id}/status",
            "download_url": f"/api/v1/exports/regions/{job_id}/download"}


@router.get("/{job_id}/status", summary="Poll a region annotation job",
            dependencies=[Depends(require_regions_enabled)])
def region_status(job_id: str):
    _job_dir(job_id)
    task = AsyncResult(job_id, app=celery_app)
    out: dict = {"job_id": job_id, "status": task.status.lower()}
    if task.successful():
        out["result"] = {**task.result, "download_url": f"/api/v1/exports/regions/{job_id}/download"}
    elif task.failed():
        logger.error("region annotation %s failed: %s", job_id, task.result)
        out["error"] = "Annotation failed. The error has been logged."
    return out


@router.get("/{job_id}/download", summary="Download the region annotation (Parquet or TSV)",
            dependencies=[Depends(require_regions_enabled), Depends(require_exports_open)])
def region_download(job_id: str, format: Literal["parquet", "tsv"] = "parquet"):
    path = _job_dir(job_id) / "regions.parquet"
    if not path.exists():
        raise HTTPException(404, "No result for this job (not finished or expired).")
    if format == "tsv":
        import polars as pl
        return Response(to_tsv(pl.read_parquet(path)), media_type="text/tab-separated-values",
                        headers={"Content-Disposition": f'attachment; filename="hicverse_regions_{job_id[:8]}.tsv"'})
    return FileResponse(path, media_type="application/vnd.apache.parquet",
                        filename=f"hicverse_regions_{job_id[:8]}.parquet")


@router.get("/{job_id}/summary", summary="Summary of a finished region annotation (for charts)",
            dependencies=[Depends(require_regions_enabled)])
def region_summary(job_id: str):
    p = _job_dir(job_id) / "summary.json"
    if not p.exists():
        raise HTTPException(404, "No summary for this job (not finished or expired).")
    return json.loads(p.read_text())
