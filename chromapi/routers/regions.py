"""
API endpoints for querying genomic region contact interactions and local Hi-C neighborhoods.
"""
from typing import Union, List, Literal, Callable, Any
from fastapi import APIRouter, HTTPException, Query
from starlette.concurrency import run_in_threadpool

from core.limits import light_semaphore, heavy_semaphore
from utils.parsing import normalize_region_params
from services.region import query_region_contacts, aggregate_region_contacts
from services.common import filter_group_samples
from services import pixel_interactions as pixel_service
from models.pixels import PixelNeighborhoodRequest
from models.contacts import ContactRecord


def _group_label(**filters: str | None) -> str:
    parts = [v for v in filters.values() if v]
    return " · ".join(parts) if parts else "All samples"

router = APIRouter(tags=["regions"])

async def run_guarded(semaphore, func: Callable[..., Any], *args, **kwargs):
    if not semaphore.acquire(blocking=False):
        raise HTTPException(
            status_code=503,
            detail="Too many concurrent queries. Try again later.",
        )

    try:
        return await run_in_threadpool(func, *args, **kwargs)
    finally:
        semaphore.release()


@router.get(
    "/regionSlice",
    summary="Query contact interactions for a genomic region",
    description="Fetch contact interaction data for a genomic region across one or more samples.",
)
async def region_query(
    chrom: str,
    start: Union[int, float, str],
    end: Union[int, float, str],
    samples: Union[str, List[str]] = Query(...),
    resolution: Literal["10kbp", "50kbp", "100kbp"] = Query("10kbp"),
    format: Literal["long", "wide"] = Query("long"),
):
    try:
        params = normalize_region_params(start, end, samples)

        result = await run_guarded(
            heavy_semaphore,
            query_region_contacts,
            chrom,
            params["start"],
            params["end"],
            params["samples"],
            resolution,
            format,
        )

        if result.is_empty():
            raise HTTPException(404, "No data found for the given query.")

        return result.to_dicts()

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(500, f"Internal error: {str(e)}")


@router.get(
    "/compare_groups",
    summary="Compare aggregated Hi-C contacts between two sample groups",
    description=(
        "Aggregate contacts for a genomic region across two independently filtered "
        "groups of samples and return both as log2-median KR OE matrices for "
        "split-diamond visualisation."
    ),
)
async def compare_groups(
    chrom: str = Query(...),
    start: int = Query(...),
    end: int = Query(...),
    resolution: Literal["10kbp", "50kbp", "100kbp"] = Query("50kbp"),
    value_col: Literal["KR_OE", "BalancedCount"] = Query("KR_OE"),
    # Group A filters
    AtlasCellLineage_A: str | None = Query(None),
    AtlasCellType_A: str | None = Query(None),
    AtlasOrgan_A: str | None = Query(None),
    DiseaseType_A: str | None = Query(None),
    CancerType_A: str | None = Query(None),
    AtlasSampleType_A: str | None = Query(None),
    # Group B filters
    AtlasCellLineage_B: str | None = Query(None),
    AtlasCellType_B: str | None = Query(None),
    AtlasOrgan_B: str | None = Query(None),
    DiseaseType_B: str | None = Query(None),
    CancerType_B: str | None = Query(None),
    AtlasSampleType_B: str | None = Query(None),
):
    try:
        samples_a = filter_group_samples(
            AtlasCellLineage_A, AtlasCellType_A, AtlasOrgan_A,
            DiseaseType_A, CancerType_A, AtlasSampleType_A,
        )
        samples_b = filter_group_samples(
            AtlasCellLineage_B, AtlasCellType_B, AtlasOrgan_B,
            DiseaseType_B, CancerType_B, AtlasSampleType_B,
        )

        if not samples_a:
            raise HTTPException(400, "Group A matched no samples")
        if not samples_b:
            raise HTTPException(400, "Group B matched no samples")

        df_a, df_b = await run_in_threadpool(
            lambda: (
                aggregate_region_contacts(chrom, start, end, samples_a, resolution, value_col),
                aggregate_region_contacts(chrom, start, end, samples_b, resolution, value_col),
            )
        )

        return {
            "chrom": chrom,
            "start": start,
            "end": end,
            "resolution": resolution,
            "group_a": {
                "label": _group_label(
                    lineage=AtlasCellLineage_A, cell_type=AtlasCellType_A,
                    organ=AtlasOrgan_A, disease=DiseaseType_A,
                    cancer=CancerType_A, sample_type=AtlasSampleType_A,
                ),
                "n_samples": len(samples_a),
                "filters": {
                    "AtlasCellLineage": AtlasCellLineage_A,
                    "AtlasCellType": AtlasCellType_A,
                    "AtlasOrgan": AtlasOrgan_A,
                    "DiseaseType": DiseaseType_A,
                    "CancerType": CancerType_A,
                    "AtlasSampleType": AtlasSampleType_A,
                },
                "data": df_a.to_dicts() if not df_a.is_empty() else [],
            },
            "group_b": {
                "label": _group_label(
                    lineage=AtlasCellLineage_B, cell_type=AtlasCellType_B,
                    organ=AtlasOrgan_B, disease=DiseaseType_B,
                    cancer=CancerType_B, sample_type=AtlasSampleType_B,
                ),
                "n_samples": len(samples_b),
                "filters": {
                    "AtlasCellLineage": AtlasCellLineage_B,
                    "AtlasCellType": AtlasCellType_B,
                    "AtlasOrgan": AtlasOrgan_B,
                    "DiseaseType": DiseaseType_B,
                    "CancerType": CancerType_B,
                    "AtlasSampleType": AtlasSampleType_B,
                },
                "data": df_b.to_dicts() if not df_b.is_empty() else [],
            },
        }

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(500, f"Internal error: {str(e)}")


@router.post(
    "/pixels/neighborhood",
    response_model=list[ContactRecord],
    summary="Query local Hi-C neighborhood around one genomic anchor",
    description=(
        "Resolve a genomic anchor to a Hi-C bin at the selected resolution, "
        "then return cis contacts involving that bin within max_bin_distance."
    ),
)
async def pixel_neighborhood_query(request: PixelNeighborhoodRequest):
    MAX_BIN_DISTANCE = 1_000_000

    if request.max_bin_distance > MAX_BIN_DISTANCE:
        raise HTTPException(
            400,
            f"max_bin_distance too large, max {MAX_BIN_DISTANCE}",
        )

    try:
        result = await run_guarded(
            light_semaphore,
            pixel_service.query_pixel_neighborhood,
            anchor=request.anchor,
            samples=request.samples,
            resolution=request.resolution,
            max_bin_distance=request.max_bin_distance,
        )

        if result.is_empty():
            raise HTTPException(
                404,
                "No contacts found for the given pixel neighborhood query.",
            )

        return result.to_dicts()

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(500, f"Internal error: {str(e)}")
