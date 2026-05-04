import os
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from typing import Literal
from core.limits import light_semaphore, heavy_semaphore

from services import (
    promoters,
)

router = APIRouter(tags=["promoters"])

@router.get("/query_promoter",
            summary="Query promoter contacts at high resolution",
            description=(
                "Query promoter contacts at high resolution. This endpoint is designed for querying promoter interactions with a focus on high-resolution data. It allows users to specify a gene of interest and retrieve contacts involving the promoter region of that gene across specified samples. The query can be constrained by a maximum bin distance to limit the scope of interactions returned."
            )
)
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

