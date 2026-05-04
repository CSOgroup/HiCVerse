"""
API endpoints for annotating loops from user-uploaded BEDPE files.
Currently only supports chr1 and 10kbp resolution.
"""
from pathlib import Path
import uuid

import polars as pl
from fastapi import APIRouter, UploadFile, File, Form, HTTPException
from fastapi.responses import FileResponse

from services.service_loops import (
    query_loops_bedpe_chr_to_chunks,
    finalize_loop_annotation_job,
)
from services.service_loop_input import read_and_validate_bedpe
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

# """
# API endpoints for annotating loops from user-uploaded BEDPE files.
# Currently only supports chr1 and 10kbp resolution.
# """

# from pathlib import Path
# import uuid
# import zipfile

# import polars as pl
# from fastapi import APIRouter, UploadFile, File, Form, HTTPException
# from fastapi.responses import FileResponse

# from services.service_loopDev import query_loops_bedpe_chr_to_chunks
# from config import JOBS_DIR

# router = APIRouter()

# JOBS_DIR = Path(JOBS_DIR)
# JOBS_DIR.mkdir(parents=True, exist_ok=True)

# def read_and_validate_bedpe(
#     path: str | Path,
#     chrom: str,
#     max_loops: int = 1000,
# ) -> pl.DataFrame:
#     df = pl.read_csv(path, separator="\t", infer_schema_length=1000)

#     required = {"chrom1", "start1", "end1", "chrom2", "start2", "end2"}
#     missing = required - set(df.columns)
#     if missing:
#         raise ValueError(f"Missing required BEDPE columns: {', '.join(sorted(missing))}")

#     if "loopID" not in df.columns:
#         df = df.with_row_index("loopID")

#     df = df.select([
#         pl.col("loopID"),
#         pl.col("chrom1").cast(pl.Utf8),
#         pl.col("start1").cast(pl.Int64),
#         pl.col("end1").cast(pl.Int64),
#         pl.col("chrom2").cast(pl.Utf8),
#         pl.col("start2").cast(pl.Int64),
#         pl.col("end2").cast(pl.Int64),
#     ])

#     df = df.filter(
#         (pl.col("chrom1") == chrom) &
#         (pl.col("chrom2") == chrom)
#     )

#     if df.is_empty():
#         raise ValueError(f"No loops found for {chrom}")

#     if df.height > max_loops:
#         raise ValueError(f"Too many loops: {df.height}. Max allowed is {max_loops}")

#     bad = df.filter(
#         (pl.col("start1") >= pl.col("end1")) |
#         (pl.col("start2") >= pl.col("end2"))
#     )
#     if not bad.is_empty():
#         raise ValueError("Some loops have invalid coordinates")

#     return df


# @router.post("/annotate")
# async def annotate_loops_bedpe(
#     file: UploadFile = File(...),
#     chrom: str = Form(...),
#     resolution: str = Form("10kbp"),
# ):
#     if chrom != "chr1":
#         raise HTTPException(status_code=400, detail="Currently only chr1 is supported")

#     if resolution != "10kbp":
#         raise HTTPException(status_code=400, detail="Currently only 10kbp is supported")

#     filename = Path(file.filename or "loops.tsv").name
#     job_id = str(uuid.uuid4())
#     job_dir = JOBS_DIR / job_id
#     chunk_dir = job_dir / "chunks"
#     job_dir.mkdir(parents=True, exist_ok=True)
#     chunk_dir.mkdir(parents=True, exist_ok=True)

#     input_path = job_dir / filename

#     with open(input_path, "wb") as f:
#         f.write(await file.read())

#     try:
#         loops_df = read_and_validate_bedpe(
#             path=input_path,
#             chrom=chrom,
#             max_loops=1000,
#         )

#         summary_df = query_loops_bedpe_chr_to_chunks(
#             loops_df=loops_df,
#             chrom=chrom,
#             out_dir=chunk_dir,
#             resolution=resolution,
#             max_keys_per_chunk=4000,
#         )

#     except ValueError as e:
#         raise HTTPException(status_code=400, detail=str(e))
#     except HTTPException:
#         raise
#     except Exception as e:
#         raise HTTPException(status_code=500, detail=f"Loop annotation failed: {e}")

#     summary_path = job_dir / "summary.parquet"
#     summary_df.write_parquet(summary_path)

#     return {
#         "job_id": job_id,
#         "chrom": chrom,
#         "resolution": resolution,
#         "n_chunks": summary_df.height,
#         "n_rows_total": int(summary_df["n_rows_written"].sum()) if summary_df.height > 0 else 0,
#         "download_url": f"/loops/{job_id}/download",
#         "summary_url": f"/loops/{job_id}/summary",
#     }


# @router.get("/{job_id}/summary")
# def download_summary(job_id: str):
#     path = JOBS_DIR / job_id / "summary.parquet"
#     if not path.exists():
#         raise HTTPException(status_code=404, detail="Summary not found")
#     return FileResponse(path, filename="summary.parquet")

# @router.get("/{job_id}/download")
# def download_chunks(job_id: str):
#     job_dir = JOBS_DIR / job_id
#     chunk_dir = job_dir / "chunks"
#     if not chunk_dir.exists():
#         raise HTTPException(status_code=404, detail="Result not found")

#     files = sorted(chunk_dir.glob("*.parquet"))
#     if not files:
#         raise HTTPException(status_code=404, detail="No chunk files found")

#     if len(files) == 1:
#         return FileResponse(files[0], filename=files[0].name)

#     zip_path = job_dir / "annotated_loops.zip"
#     if not zip_path.exists():
#         with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
#             for f in files:
#                 zf.write(f, arcname=f.name)

#     return FileResponse(zip_path, filename="annotated_loops.zip")
