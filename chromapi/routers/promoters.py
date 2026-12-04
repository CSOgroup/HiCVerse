"""
Endpoints for querying promoter contact profiles and gene name autocomplete.
"""
from fastapi import APIRouter, HTTPException, Query, Depends
from fastapi.responses import JSONResponse

from config import MAX_PIXEL_QUERY_SIZE, MAX_HEATMAP_CELLS
from core.limits import heavy_semaphore, light_semaphore, run_guarded
from core.cache import cached_json, make_key
from core.errors import internal_error
from core.security import require_read_key
from state import AppState, get_app_state, state
from services import promoters
from services.common import filter_group_samples
from services import heavy_queries
from core import jobs as query_jobs
from core.cache import _get as cache_get
from models.promoters import (
    PromoterContactRecord,
    PromoterProfileResponse,
    PromoterHeatmapResponse,
)
from models.responses import GeneAutocompleteResponse


router = APIRouter(tags=["promoters"])


@router.get(
    "/query_promoter",
    response_model=list[PromoterContactRecord],
    summary="Query promoter contacts at high resolution",
    description=(
        "Query promoter contacts involving promoter bins "
        "for a specified gene across selected samples."
    ),
    dependencies=[Depends(require_read_key)],
)
async def query_promoters_high_res(
    gene_id: str = Query(...),
    samples: str = Query(...),
    max_bin_distance: int = Query(10, ge=0, le=500),
):

    # --------------------------------------------------
    # SAFETY LIMITS
    # --------------------------------------------------

    sample_list = promoters.parse_samples(samples)

    if not sample_list:
        raise HTTPException(400, "No samples provided")

    if len(sample_list) > MAX_PIXEL_QUERY_SIZE:
        raise HTTPException(
            400,
            f"Too many samples. Max {MAX_PIXEL_QUERY_SIZE}.",
        )

    # --------------------------------------------------
    # RUN QUERY
    # --------------------------------------------------

    try:

        # Heavy: raw per-sample contacts, up to MAX_PIXEL_QUERY_SIZE samples.
        r = await run_guarded(
            heavy_semaphore,
            promoters.query_promoter_contacts,
            gene_id=gene_id,
            samples=sample_list,
            max_bin_distance=max_bin_distance,
        )

        return r.to_dicts()

    except HTTPException:
        raise          # 404 unknown gene / sample, 503 busy: not internal errors
    except Exception as e:
        raise internal_error(e, "promoter_contacts")

@router.get(
    "/query_promoter_profile",
    response_model=PromoterProfileResponse,
    summary="Query aggregated promoter contact profile",
    description=(
        "Query promoter contacts for samples matching metadata filters "
        "and return a median oe profile for frontend visualization."
    ),
)
async def query_promoter_profile(
    gene_id: str = Query(...),
    max_bin_distance: int = Query(100, ge=0, le=500),
    AtlasSampleType: str | None = Query(None),
    AtlasCellLineage: str | None = Query(None),
    AtlasCellType: str | None = Query(None),
    DiseaseType: str | None = Query(None),
    CancerType: str | None = Query(None),
    AtlasTissue: str | None = Query(None),
    min_cis_contacts: float | None = Query(
        None, ge=0, description="Minimum total cis contacts a sample must have to enter the group. A sequencing-depth floor, applied before any group size cap. Omit or 0 to disable."
    ),
    state: AppState = Depends(get_app_state),
):
    key = make_key("query_promoter_profile", {
        "gene_id": gene_id,
        "max_bin_distance": max_bin_distance,
        "filters": [AtlasSampleType, AtlasCellLineage, AtlasCellType,
                    DiseaseType, CancerType, AtlasTissue],
        # Keyed as well as queried: otherwise a thresholded and an unthresholded
        # request hash alike and serve each other's cached result.
        "min_cis_contacts": min_cis_contacts,
    })

    try:
        async def _compute():
            sample_list = filter_group_samples(
                AtlasCellLineage=AtlasCellLineage,
                AtlasCellType=AtlasCellType,
                AtlasTissue=AtlasTissue,
                DiseaseType=DiseaseType,
                CancerType=CancerType,
                AtlasSampleType=AtlasSampleType,
                min_cis_contacts=min_cis_contacts,
                max_samples=None,
            )

            if not sample_list:
                raise HTTPException(
                    404,
                    "No samples found for selected metadata filters",
                )

            if len(sample_list) > MAX_PIXEL_QUERY_SIZE:
                raise HTTPException(
                    400,
                    f"Too many matching samples: {len(sample_list)}. Max {MAX_PIXEL_QUERY_SIZE}. "
                    "Please add more specific filters.",
                )

            # Light: aggregated profile — ~2s and a ~40 KB payload even at n=426.
            df = await run_guarded(
                light_semaphore,
                promoters.query_promoter_contact_profile,
                gene_id=gene_id,
                samples=sample_list,
                max_bin_distance=max_bin_distance,
            )

            return {
                "gene_id": gene_id,
                "filters": {
                    "AtlasSampleType": AtlasSampleType,
                    "AtlasCellLineage": AtlasCellLineage,
                    "AtlasCellType": AtlasCellType,
                    "DiseaseType": DiseaseType,
                    "CancerType": CancerType,
                    "AtlasTissue": AtlasTissue,
                },
                "n_samples": len(sample_list),
                "samples": sample_list,
                "max_bin_distance": max_bin_distance,
                "n_bins": df.height,
                "data": df.to_dicts(),
            }

        return await cached_json(key, _compute)

    except HTTPException:
        raise

    except Exception as e:
        raise internal_error(e, "promoter_profile")

@router.get(
    "/query_promoter_heatmap",
    response_model=PromoterHeatmapResponse,
    summary="Query per-sample promoter contact heatmap",
    description=(
        "Returns per-sample, per-bin log2 oe values for heatmap visualization "
        "with metadata annotations (cell lineage, cell type) per sample."
    ),
    dependencies=[Depends(require_read_key)],
)
async def query_promoter_heatmap(
    gene_id: str = Query(...),
    max_bin_distance: int = Query(50, ge=0, le=500),
    AtlasSampleType: str | None = Query(None),
    AtlasCellLineage: str | None = Query(None),
    AtlasCellType: str | None = Query(None),
    DiseaseType: str | None = Query(None),
    CancerType: str | None = Query(None),
    AtlasTissue: str | None = Query(None),
    min_cis_contacts: float | None = Query(
        None, ge=0, description="Minimum total cis contacts a sample must have to enter the group. A sequencing-depth floor, applied before any group size cap. Omit or 0 to disable."
    ),
    job: bool = Query(False, description="Run as a background job: answers 202 with a job id (poll /api/v1/jobs/{id}, then fetch its /result) unless the result is already cached."),
    state: AppState = Depends(get_app_state),
):
    key = make_key("query_promoter_heatmap", {
        "gene_id": gene_id,
        "max_bin_distance": max_bin_distance,
        "filters": [AtlasSampleType, AtlasCellLineage, AtlasCellType,
                    DiseaseType, CancerType, AtlasTissue],
        # Keyed as well as queried: otherwise a thresholded and an unthresholded
        # request hash alike and serve each other's cached result.
        "min_cis_contacts": min_cis_contacts,
    })

    try:
        p = {
            "gene_id": gene_id, "max_bin_distance": max_bin_distance, "min_cis_contacts": min_cis_contacts,
            "filters": dict(zip(heavy_queries.HEATMAP_FILTERS, [AtlasSampleType, AtlasCellLineage, AtlasCellType,
                                                                DiseaseType, CancerType, AtlasTissue])),
        }
        if job and query_jobs.jobs_available():
            hit = await cache_get(key)
            if hit is not None:
                return hit
            return JSONResponse(query_jobs.queued_response(query_jobs.submit("promoter_heatmap", p, key)),
                                status_code=202)

        async def _compute():
            # Heavy: per-sample matrix — ~4.4s and a 19.9 MB payload at n=426.
            return await run_guarded(heavy_semaphore, heavy_queries.promoter_heatmap, p, state.M_main)

        return await cached_json(key, _compute)

    except HTTPException:
        raise

    except Exception as e:
        raise internal_error(e, "promoter_heatmap")


@router.get(
    "/gene_names/autocomplete",
    response_model=GeneAutocompleteResponse,
    summary="Autocomplete gene names",
    description=(
        "Return up to `limit` gene names whose symbol starts with the query string `q`. "
        "Case-insensitive prefix match against the set of genes with known promoter bins."
    ),
)
def autocomplete_genes(q: str = "", limit: int = 20):
    promoters.ensure_metadata_loaded()

    q = q.strip().upper()
    genes = state.PROMOTER_GENES

    if not q:
        return {"query": q, "genes": genes[:limit]}

    matches = [gene for gene in genes if gene.upper().startswith(q)]

    return {"query": q, "genes": matches[:limit]}
