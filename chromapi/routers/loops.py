"""
API endpoints for annotating loops from user-uploaded BEDPE files.
Currently only supports chr1 and 10kbp resolution.
"""
from pathlib import Path
import uuid

import polars as pl
from fastapi import APIRouter, UploadFile, File, Form, HTTPException
from fastapi.responses import FileResponse

from services.loops import (
    query_loops_bedpe_chr_to_chunks,
    finalize_loop_annotation_job,
)
from services.loop_input import read_and_validate_bedpe
from config import JOBS_DIR

router = APIRouter()

JOBS_DIR = Path(JOBS_DIR)
JOBS_DIR.mkdir(parents=True, exist_ok=True)

@router.post("/annotate")
async def annotate_loops_bedpe(
    file: UploadFile = File(...),
    chrom: str = Form(...),
    resolution: str = Form("10kbp"),
):
    if chrom != "chr1":
        raise HTTPException(status_code=400, detail="Currently only chr1 is supported")

    if resolution != "10kbp":
        raise HTTPException(status_code=400, detail="Currently only 10kbp is supported")

    filename = Path(file.filename or "loops.tsv").name
    job_id = str(uuid.uuid4())
    job_dir = JOBS_DIR / job_id
    chunk_dir = job_dir / "chunks"
    output_dir = job_dir / "outputs"

    job_dir.mkdir(parents=True, exist_ok=True)
    chunk_dir.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)

    input_path = job_dir / filename

    file_bytes = await file.read()
    if not file_bytes:
        raise HTTPException(status_code=400, detail="Uploaded file is empty")

    with open(input_path, "wb") as f:
        f.write(file_bytes)

    try:
        loops_df = read_and_validate_bedpe(
            path=input_path,
            chrom=chrom,
            max_loops=1000,
        )

        summary_df = query_loops_bedpe_chr_to_chunks(
            loops_df=loops_df,
            chrom=chrom,
            out_dir=chunk_dir,
            resolution=resolution,
            max_keys_per_chunk=4000,
        )

        finalize_info = finalize_loop_annotation_job(
            chunk_dir=chunk_dir,
            output_dir=output_dir,
            summary_df=summary_df,
        )

    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Loop annotation failed: {e}")

    return {
        "job_id": job_id,
        "chrom": chrom,
        "resolution": resolution,
        "n_chunks": summary_df.height,
        "n_rows_total": int(summary_df["n_rows_written"].sum()) if summary_df.height > 0 else 0,
        "download_tsv_gz": f"/loops/{job_id}/download/tsv",
        "download_parquet": f"/loops/{job_id}/download/parquet",
        "summary_url": f"/loops/{job_id}/summary",
        "files": finalize_info,
    }

@router.get("/{job_id}/summary")
def download_summary(job_id: str):
    path = JOBS_DIR / job_id / "outputs" / "summary.json"
    if not path.exists():
        raise HTTPException(status_code=404, detail="Summary not found")
    return FileResponse(path, filename="summary.json")


@router.get("/{job_id}/download/tsv")
def download_tsv(job_id: str):
    path = JOBS_DIR / job_id / "outputs" / "annotated_loops.tsv.gz"
    if not path.exists():
        raise HTTPException(status_code=404, detail="TSV output not found")
    return FileResponse(path, filename="annotated_loops.tsv.gz")


@router.get("/{job_id}/download/parquet")
def download_parquet(job_id: str):
    path = JOBS_DIR / job_id / "outputs" / "annotated_loops.parquet"
    if not path.exists():
        raise HTTPException(status_code=404, detail="Parquet output not found")
    return FileResponse(path, filename="annotated_loops.parquet")

