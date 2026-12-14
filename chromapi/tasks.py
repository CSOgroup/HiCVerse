import logging
from pathlib import Path

from worker import celery_app
from config import JOBS_DIR, JOBS_MAX_GB, JOBS_TTL_HOURS
from models.chrom import ChromosomeExportRequest
from services.chromosome_export import chromosome_export_to_parquet
from services.jobs_cleanup import sweep_jobs

logger = logging.getLogger(__name__)


@celery_app.task(name="tasks.cleanup_jobs_task")
def cleanup_jobs_task() -> dict:
    """Hourly retention sweep of JOBS_DIR — see services/jobs_cleanup.py."""
    return sweep_jobs(JOBS_DIR, ttl_hours=JOBS_TTL_HOURS, max_gb=JOBS_MAX_GB)


@celery_app.task(name="tasks.chromosome_export_task")
def chromosome_export_task(req_data: dict):
    logger.info("Starting chromosome export task")
    req = ChromosomeExportRequest(**req_data)
    result = chromosome_export_to_parquet(req)
    logger.info("Finished chromosome export task")
    return result


# --------------------------------------------------------------------------
# Pixel / loop export — metadata-group selected, Parquet only. Two input modes
# (a genomic region, or an uploaded BEDPE loop list); both scoped to a sample
# group and written to {JOBS_DIR}/{job_id}/pixels.parquet.
# --------------------------------------------------------------------------
def _resolve_chromapi_ids(atlas_ids: list[str]) -> list[int]:
    """Map AtlasIDs to ChromAPI_IDs via loaded state (the worker loads state at init)."""
    from services.common import ensure_metadata_loaded
    from state import state

    ensure_metadata_loaded()
    mapping = state.SAMPLE_TO_ID or {}
    return [int(mapping[a]) for a in atlas_ids if a in mapping]


@celery_app.task(name="tasks.pixel_region_export_task")
def pixel_region_export_task(
    job_id: str,
    atlas_ids: list[str],
    chrom: str,
    start: int,
    end: int,
    resolution: str,
) -> dict:
    from config import EXPORT_COMPRESSION, JOBS_DIR
    from services.region import query_region_contacts

    logger.info("Starting pixel region export job_id=%s chrom=%s", job_id, chrom)
    job_dir = Path(JOBS_DIR) / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    out_path = job_dir / "pixels.parquet"

    df = query_region_contacts(
        chrom=chrom, start=start, end=end,
        samples=atlas_ids, resolution=resolution, format="long",
    )
    if df.is_empty():
        raise ValueError("Export produced zero rows for this region/group.")

    # Same schema as the chromosome and loop exports (services/common.to_export_schema).
    from services.common import to_export_schema
    df = to_export_schema(df)
    df.write_parquet(out_path, compression=EXPORT_COMPRESSION)
    logger.info("Finished pixel region export job_id=%s n_rows=%d", job_id, df.height)
    return {
        "job_id": job_id,
        "mode": "region",
        "chrom": chrom,
        "resolution": resolution,
        "n_rows": df.height,
        "n_samples": int(df["AtlasID"].n_unique()),
        "file": out_path.name,
    }


@celery_app.task(name="tasks.pixel_loop_export_task")
def pixel_loop_export_task(
    job_id: str,
    input_path: str,
    atlas_ids: list[str],
    chrom: str,
    resolution: str,
) -> dict:
    from config import JOBS_DIR
    from services.loop_input import read_and_validate_bedpe
    from services.loops import query_loops_bedpe_chr_to_chunks, _merge_loop_chunks_to_parquet

    logger.info("Starting pixel loop export job_id=%s chrom=%s", job_id, chrom)
    job_dir = Path(JOBS_DIR) / job_id
    chunk_dir = job_dir / "chunks"
    out_path = job_dir / "pixels.parquet"
    job_dir.mkdir(parents=True, exist_ok=True)

    chromapi_ids = _resolve_chromapi_ids(atlas_ids)
    if not chromapi_ids:
        raise ValueError("No known samples in the selected group.")

    loops_df = read_and_validate_bedpe(path=Path(input_path), chrom=chrom, max_loops=1000)
    summary_df = query_loops_bedpe_chr_to_chunks(
        loops_df=loops_df, chrom=chrom, out_dir=chunk_dir,
        resolution=resolution, chromapi_ids=chromapi_ids,
    )
    if summary_df.height == 0:
        raise ValueError("Export produced zero rows (no contacts for these loops/samples).")

    _merge_loop_chunks_to_parquet(chunk_dir, out_path)
    n_rows = int(summary_df["n_rows_written"].sum())
    logger.info("Finished pixel loop export job_id=%s n_rows=%d", job_id, n_rows)
    return {
        "job_id": job_id,
        "mode": "loops",
        "chrom": chrom,
        "resolution": resolution,
        "n_rows": n_rows,
        "n_samples": len(chromapi_ids),
        "file": out_path.name,
    }


@celery_app.task(name="tasks.region_annotation_task")
def region_annotation_task(job_id: str, input_path: str, atlas_ids: list[str], min_group: int) -> dict:
    """Annotate an uploaded BED against the domains of the selected maps (services/region_annotation.py)."""
    import json

    from config import JOBS_DIR, POLARS_S3_OPTIONS, REGIONS_DOMAINS, REGIONS_MAX, REGIONS_MAX_WIDTH
    from services.common import ensure_metadata_loaded
    from services.region_annotation import annotate, read_bed
    from state import state

    job_dir = Path(JOBS_DIR) / job_id
    ensure_metadata_loaded()
    meta = state.M_main.select("AtlasID", "AtlasCellLineage")
    lineage_of = {a: l for a, l in zip(meta["AtlasID"], meta["AtlasCellLineage"]) if a in set(atlas_ids)}
    regions, notes = read_bed(Path(input_path).read_bytes(), REGIONS_MAX, REGIONS_MAX_WIDTH)
    opts = POLARS_S3_OPTIONS if str(REGIONS_DOMAINS).startswith("s3://") else None
    res, summary = annotate(regions, lineage_of, str(REGIONS_DOMAINS), opts, min_group=min_group)
    res.write_parquet(job_dir / "regions.parquet")
    summary = {**summary, **notes}
    (job_dir / "summary.json").write_text(json.dumps(summary))
    logger.info("Finished region annotation job_id=%s regions=%d maps=%d", job_id, summary["n_regions"], len(lineage_of))
    return {"job_id": job_id, "mode": "regions", "n_rows": res.height, "summary": summary, "file": "regions.parquet"}


@celery_app.task(name="tasks.query_job_task", bind=True)
def query_job_task(self, name: str, params: dict, cache_key: str) -> dict:
    """An interactive heavy query (core/jobs.py). The result goes into the response cache under
    the endpoint's own key; this task returns only a status record."""
    import json

    import redis
    from fastapi import HTTPException

    from config import CACHE_REDIS_URL
    from core.jobs import RESULT_TTL_S
    from services.heavy_queries import JOBS

    fn = JOBS.get(name)
    if fn is None:
        return {"ok": False, "status_code": 400, "detail": f"Unknown query job '{name}'"}
    try:
        result = fn(params)
    except HTTPException as e:
        return {"ok": False, "status_code": e.status_code, "detail": e.detail}
    payload = json.dumps(result, default=str).encode("utf-8")
    redis.Redis.from_url(CACHE_REDIS_URL, socket_timeout=10).set(cache_key, payload, ex=RESULT_TTL_S)
    logger.info("query job %s %s: %.1f MB cached", name, self.request.id, len(payload) / 1e6)
    return {"ok": True, "cache_key": cache_key}
