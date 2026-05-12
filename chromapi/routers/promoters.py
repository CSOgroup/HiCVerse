"""
Service for querying promoter contacts at high resolution.
"""
import os

from fastapi import APIRouter, HTTPException, Query
from starlette.concurrency import run_in_threadpool

from services import promoters

router = APIRouter(tags=["promoters"])

@router.get(
    "/query_promoter",
    summary="Query promoter contacts at high resolution",
    description=(
        "Query promoter contacts involving promoter bins "
        "for a specified gene across selected samples."
    ),
)
async def query_promoters_high_res(
    gene_id: str = Query(...),
    samples: str = Query(...),
    max_bin_distance: int = Query(10),
):

    # --------------------------------------------------
    # SAFETY LIMITS
    # --------------------------------------------------

    MAX_BIN_DISTANCE = 500
    MAX_SAMPLES = 50

    sample_list = promoters.parse_samples(samples)

    if not sample_list:
        raise HTTPException(400, "No samples provided")

    if len(sample_list) > MAX_SAMPLES:
        raise HTTPException(
            400,
            f"Too many samples. Max {MAX_SAMPLES}.",
        )

    if max_bin_distance > MAX_BIN_DISTANCE:
        raise HTTPException(
            400,
            f"max_bin_distance too large. Max {MAX_BIN_DISTANCE}",
        )

    # --------------------------------------------------
    # RUN QUERY
    # --------------------------------------------------

    try:

        r = await run_in_threadpool(
            promoters.query_promoter_contacts,
            gene_id=gene_id,
            samples=sample_list,
            max_bin_distance=max_bin_distance,
        )

        return r.to_dicts()

    except Exception as e:
        raise HTTPException(500, str(e))

# import os
# from fastapi import APIRouter, HTTPException, Query
# from fastapi.responses import FileResponse, JSONResponse, Response
# from starlette.concurrency import run_in_threadpool

# from typing import Literal
# from core.limits import light_semaphore, heavy_semaphore

# from services import (
#     promoters,
# )

# router = APIRouter(tags=["promoters"])

# @router.get("/query_promoter",
#             summary="Query promoter contacts at high resolution",
#             description=(
#                 "Query promoter contacts at high resolution. This endpoint is designed for querying promoter interactions with a focus on high-resolution data. It allows users to specify a gene of interest and retrieve contacts involving the promoter region of that gene across specified samples. The query can be constrained by a maximum bin distance to limit the scope of interactions returned."
#             )
# )
# async def query_promoters_high_res(
#     gene_id: str = Query(...),
#     samples: str = Query(...),
#     max_bin_distance: int = 10,
# ):
#     MAX_BIN_DISTANCE = 1_000_000

#     if max_bin_distance > MAX_BIN_DISTANCE:
#         raise HTTPException(400, f"max_bin_distance too large, max {MAX_BIN_DISTANCE}")

#     if not light_semaphore.acquire(blocking=False):
#         raise HTTPException(503, "Too many concurrent light queries. Try again later.")

#     try:
#         r = await run_in_threadpool(
#             high_res_query.query_promoter_contacts,
#             gene_id=gene_id,
#             samples=samples,
#             max_bin_distance=max_bin_distance,
#         )
#         return r.to_dicts()

#     finally:
#         light_semaphore.release()

# ----
# Endopint with celery
# import os

# from fastapi import APIRouter, HTTPException, Query
# from celery.result import AsyncResult

# from worker import celery_app
# from tasks import query_promoter_task

# router = APIRouter(tags=["promoters"])


# @router.post(
#     "/query_promoter",
#     summary="Queue promoter contact query",
#     description=(
#         "Launch a promoter contact query asynchronously "
#         "through Celery workers."
#     ),
# )
# async def query_promoters_high_res(
#     gene_id: str = Query(...),
#     samples: str = Query(...),
#     max_bin_distance: int = 10,
# ):
#     MAX_BIN_DISTANCE = 1_000_000

#     if max_bin_distance > MAX_BIN_DISTANCE:
#         raise HTTPException(
#             400,
#             f"max_bin_distance too large, max {MAX_BIN_DISTANCE}",
#         )

#     task = query_promoter_task.delay(
#         gene_id=gene_id,
#         samples=samples,
#         max_bin_distance=max_bin_distance,
#     )

#     return {
#         "task_id": task.id,
#         "status": "queued",
#     }


# @router.get(
#     "/query_promoter/{task_id}",
#     summary="Get promoter query status/result",
# )
# async def promoter_query_status(task_id: str):

#     result = AsyncResult(task_id, app=celery_app)

#     if result.state == "PENDING":
#         return {
#             "status": "pending",
#         }

#     if result.state == "STARTED":
#         return {
#             "status": "running",
#         }

#     if result.state == "FAILURE":
#         return {
#             "status": "error",
#             "error": str(result.result),
#         }

#     if result.state == "SUCCESS":
#         return {
#             "status": "done",
#             "result": result.result,
#         }

#     return {
#         "status": result.state.lower(),
#     }
