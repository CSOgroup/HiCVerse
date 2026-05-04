import os
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from typing import Literal
from core.limits import light_semaphore, heavy_semaphore

from services import (
    promoters,
)

router = APIRouter()

@router.get("/promoters/query")
async def query_promoters_high_res(
    gene_id: str = Query(...),
    samples: str = Query(...),
    max_bin_distance: int = 10,
):
    MAX_BIN_DISTANCE = 1_000_000

    if max_bin_distance > MAX_BIN_DISTANCE:
        raise HTTPException(400, f"max_bin_distance too large, max {MAX_BIN_DISTANCE}")

    if not light_semaphore.acquire(blocking=False):
        raise HTTPException(503, "Too many concurrent light queries. Try again later.")

    try:
        r = await run_in_threadpool(
            high_res_query.query_promoter_contacts,
            gene_id=gene_id,
            samples=samples,
            max_bin_distance=max_bin_distance,
        )
        return r.to_dicts()

    finally:
        light_semaphore.release()

# @router.get("/query_promoters_fast")
# def query_promoters_high_res(
#     gene_id: str = Query(..., description="Gene ID to query promoter contacts for"),
#     samples: str = Query(..., description="Comma-separated list of sample IDs to query"),
#     max_bin_distance: int = 10
# ):
#     # Parse samples

#     # Validate distance
#     MAX_BIN_DISTANCE = 1000000
#     if max_bin_distance > MAX_BIN_DISTANCE:
#         raise HTTPException(
#             status_code=400,
#             detail=f"max_bin_distance too large (max {MAX_BIN_DISTANCE})"
#         )

#     # Concurrency control
#     if not light_semaphore.acquire(blocking=False):
#         raise HTTPException(
#             status_code=503,
#             detail="Too many concurrent light queries. Try again later."
#         )
#     try:
#         r = high_res_query.query_promoter_contacts(
#             gene_id=gene_id,
#             samples=samples,
#             max_bin_distance=max_bin_distance
#         )

#         return JSONResponse(r.to_dicts())
#     finally:
#         light_semaphore.release()

## my server send now response 1042]: 'Too many concurrent light queries. Try again later.'
## need to test if semaphore is released properly after query completes or if it can get stuck in a way that it never releases and causes all subsequent queries to fail with 503. Also need to test if the concurrency control is working as intended (i.e. allowing up to the max number of concurrent queries and then returning 503 for additional ones).
