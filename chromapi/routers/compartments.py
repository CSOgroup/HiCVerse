from fastapi import APIRouter, Query
from fastapi.responses import Response
from typing import Literal, List

from services import subcomp as comp_service
from fastapi.concurrency import run_in_threadpool

router = APIRouter(tags=["compartments"])

# ---------- Region (window query) ----------
@router.get(
    "/region",
    summary="Fetch subcompartment data for a genomic region",
    description=(
        "Returns subcompartment annotations for one or more samples within a "
        "specified genomic window. Results can be returned in long format or "
        "pivoted into a wide sample-by-region matrix."
    ),
    response_description="Subcompartment records for the requested genomic interval.",
)
async def subcomp_region(
    chrom: str = Query(
        ...,
        description="Chromosome name.",
        examples=["chr1", "chrX"],
    ),
    start: int = Query(
        ...,
        ge=0,
        description="Start coordinate of the genomic window, 0-based.",
        examples=[1000000],
    ),
    end: int = Query(
        ...,
        gt=0,
        description="End coordinate of the genomic window.",
        examples=[2000000],
    ),
    samples: List[str] = Query(
        ...,
        description="One or more sample IDs to query.",
        examples=[["sampleA", "sampleB"]],
    ),
    resolution: Literal["10kbp", "50kbp"] = Query(
        "50kbp",
        description="Genomic bin resolution.",
    ),
    format: Literal["long", "wide"] = Query(
        "long",
        description=(
            "Output format. `long` returns one row per sample/bin; "
            "`wide` returns a pivoted matrix."
        ),
    ),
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
@router.get(
    "/chrom",
    summary="Fetch whole-chromosome subcompartment matrix",
    description=(
        "Returns subcompartment data for an entire chromosome at the selected "
        "resolution. Results can be returned as JSON or downloaded as CSV."
    ),
    response_description="Whole-chromosome subcompartment matrix.",
)
async def subcomp_chrom(
    chrom: str = Query(
        ...,
        description="Chromosome name.",
        examples=["chr1", "chrX"],
    ),
    resolution: Literal["10kbp", "50kbp"] = Query(
        "50kbp",
        description="Genomic bin resolution.",
    ),
    format: Literal["json", "csv"] = Query(
        "json",
        description="Response format. Use `csv` to download a CSV file.",
    ),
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

# from fastapi import APIRouter, Query
# from fastapi.responses import Response
# from typing import Literal, List

# from services import subcomp as comp_service
# from fastapi.concurrency import run_in_threadpool

# router = APIRouter()

# # ---------- Region (window query) ----------
# @router.get("/subcomp/region")
# async def subcomp_region(
#     chrom: str,
#     start: int,
#     end: int,
#     samples: List[str] = Query(...),
#     resolution: Literal["10kbp", "50kbp"] = "50kbp",
#     format: Literal["long", "wide"] = "long",
# ):
#     df = await run_in_threadpool(
#         comp_service.fetch_subcomp_long,
#         samples,
#         chrom,
#         start,
#         end,
#         resolution,
#     )

#     if df.is_empty():
#         return []

#     if format == "wide":
#         df = comp_service.pivot_to_matrix(df)

#     return df.to_dicts()

# # ---------- Whole chromosome ----------
# @router.get("/subcomp/chrom")
# async def subcomp_chrom(
#     chrom: str,
#     resolution: Literal["10kbp", "50kbp"] = "50kbp",
#     format: Literal["json", "csv"] = "json",
# ):
#     df = await run_in_threadpool(
#         comp_service.chr_subcomp_mat,
#         chrom,
#         resolution,
#     )

#     if df.is_empty():
#         return []

#     if format == "csv":
#         return Response(
#             content=df.write_csv(),
#             media_type="text/csv",
#             headers={"Content-Disposition": f"attachment; filename={chrom}.csv"},
#         )

#     return df.to_dicts()
