from fastapi import APIRouter, Query
from fastapi.responses import Response
from typing import Literal, List

from services import service_subcomp as comp_service
from fastapi.concurrency import run_in_threadpool

router = APIRouter()

# ---------- Region (window query) ----------
@router.get("/v1/subcomp/region")
async def subcomp_region(
    chrom: str,
    start: int,
    end: int,
    samples: List[str] = Query(...),
    resolution: Literal["10kbp", "50kbp"] = "50kbp",
    format: Literal["long", "wide"] = "long",
):
    df = await run_in_threadpool(
        comp_service.fetch_subcomp_long,
        samples,
        chrom,
        start,
        end,
        resolution,
    )

    if df.is_empty():
        return []

    if format == "wide":
        df = comp_service.pivot_to_matrix(df)

    return df.to_dicts()


# ---------- Whole chromosome ----------
@router.get("/v1/subcomp/chrom")
async def subcomp_chrom(
    chrom: str,
    resolution: Literal["10kbp", "50kbp"] = "50kbp",
    format: Literal["json", "csv"] = "json",
):
    df = await run_in_threadpool(
        comp_service.chr_subcomp_mat,
        chrom,
        resolution,
    )

    if df.is_empty():
        return []

    if format == "csv":
        return Response(
            content=df.write_csv(),
            media_type="text/csv",
            headers={"Content-Disposition": f"attachment; filename={chrom}.csv"},
        )

    return df.to_dicts()
## geenrate curl command for this on local host wit 8080 treafik
