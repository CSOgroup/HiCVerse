import logging

from worker import celery_app
from models.chrom import ChromosomeExportRequest
from services.chromosome_export import chromosome_export_to_parquet
from services.common import ensure_state_loaded

logger = logging.getLogger(__name__)

@celery_app.task(name="tasks.chromosome_export_task")
def chromosome_export_task(req_data: dict):

    logger.info("Starting chromosome export task")

    req = ChromosomeExportRequest(**req_data)

    result = chromosome_export_to_parquet(req)

    logger.info("Finished chromosome export task")

    return result

