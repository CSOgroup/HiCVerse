import logging
from pathlib import Path

from worker import celery_app
from models.chrom import ChromosomeExportRequest
from services.chromosome_export import chromosome_export_to_parquet

logger = logging.getLogger(__name__)


@celery_app.task(name="tasks.chromosome_export_task")
def chromosome_export_task(req_data: dict):
    logger.info("Starting chromosome export task")
    req = ChromosomeExportRequest(**req_data)
    result = chromosome_export_to_parquet(req)
    logger.info("Finished chromosome export task")
    return result


@celery_app.task(name="tasks.loop_annotation_task")
def loop_annotation_task(
    job_id: str,
    input_path: str,
    chrom: str,
    resolution: str,
) -> dict:
    from config import JOBS_DIR
    from services.loop_input import read_and_validate_bedpe
    from services.loops import query_loops_bedpe_chr_to_chunks, finalize_loop_annotation_job

    logger.info("Starting loop annotation task job_id=%s chrom=%s", job_id, chrom)

    job_dir = Path(JOBS_DIR) / job_id
    chunk_dir = job_dir / "chunks"
    output_dir = job_dir / "outputs"

    loops_df = read_and_validate_bedpe(
        path=Path(input_path),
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

    finalize_loop_annotation_job(
        chunk_dir=chunk_dir,
        output_dir=output_dir,
        summary_df=summary_df,
        job_id=job_id,
        chrom=chrom,
        resolution=resolution,
    )

    n_rows = int(summary_df["n_rows_written"].sum()) if summary_df.height > 0 else 0
    logger.info("Finished loop annotation task job_id=%s n_rows=%d", job_id, n_rows)

    return {
        "job_id": job_id,
        "chrom": chrom,
        "resolution": resolution,
        "n_chunks": summary_df.height,
        "n_rows_total": n_rows,
    }

