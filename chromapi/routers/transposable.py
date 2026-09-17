"""
Endpoints for querying intact L1 transposable element contact profiles.
"""
from fastapi import APIRouter, HTTPException, Query, Depends
from core.limits import light_semaphore, run_guarded
from core.errors import internal_error

from config import MAX_PIXEL_QUERY_SIZE
from state import AppState, get_app_state
from services import transposable as te_service
from services.common import filter_group_samples
from models.common import ValueColumn
from models.responses import L1ProfileResponse, L1AutocompleteResponse

router = APIRouter(tags=["transposable"])


@router.get(
    "/query_l1intact_profile",
    response_model=L1ProfileResponse,
    summary="Query L1INTACT contact profile",
    description=(
        "Query the aggregated contact profile for an intact L1 transposable element "
        "across samples matching optional metadata filters."
    ),
)
async def query_l1intact_profile(
    uid: str = Query(..., description="L1CHARITE intact UID"),
    max_bin_distance: int = Query(100, ge=0, le=500),
    value: ValueColumn = Query("KR_OE"),
    AtlasSampleType: str | None = Query(None),
    AtlasCellLineage: str | None = Query(None),
    AtlasCellType: str | None = Query(None),
    # Was missing while every sibling profile endpoint accepted it, and the frontend has
    # always sent it here (visualization.ts:426) and put it in the chart legend
    # (:463). FastAPI drops an undeclared query parameter, so a profile labelled
    # "L1 ... · Blood" was computed over every tissue in the atlas, with nothing to say so.
    AtlasTissue: str | None = Query(None),
    DiseaseType: str | None = Query(None),
    CancerType: str | None = Query(None),
    min_cis_contacts: float | None = Query(
        None, ge=0,
        description=(
            "Minimum total cis contacts a sample must have to enter the group. A "
            "sequencing-depth floor, applied before any group size cap. Omit or 0 "
            "to disable."
        ),
    ),
    state: AppState = Depends(get_app_state),
):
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
        raise HTTPException(404, "No samples found for selected metadata filters")

    if len(sample_list) > MAX_PIXEL_QUERY_SIZE:
        raise HTTPException(
            400,
            f"Too many matching samples: {len(sample_list)}. Max {MAX_PIXEL_QUERY_SIZE}. "
            "Please add more specific filters.",
        )

    try:
        # Light: aggregated profile, small payload (same shape as promoter profile).
        df = await run_guarded(
            light_semaphore,
            te_service.query_l1intact_contact_profile,
            uid=uid,
            samples=sample_list,
            max_bin_distance=max_bin_distance,
            value=value,
        )

        if df.is_empty():
            raise HTTPException(
                404,
                f"No contacts found for L1 UID '{uid}' with the selected sample filters. "
                "Try broadening filters or checking the UID.",
            )

        return {
            "uid": uid,
            "filters": {
                "AtlasSampleType": AtlasSampleType,
                "AtlasCellLineage": AtlasCellLineage,
                "AtlasCellType": AtlasCellType,
                "AtlasTissue": AtlasTissue,
                "DiseaseType": DiseaseType,
                "CancerType": CancerType,
            },
            "n_samples": len(sample_list),
            "samples": sample_list,
            "max_bin_distance": max_bin_distance,
            "n_bins": df.height,
            "data": df.to_dicts(),
        }

    except HTTPException:
        raise

    except Exception as e:
        raise internal_error(e, "transposable_profile")


@router.get(
    "/l1_ids/autocomplete",
    response_model=L1AutocompleteResponse,
    summary="Autocomplete L1INTACT UIDs",
    description=(
        "Return up to `limit` intact L1 UIDs whose identifier starts with the query string `q`. "
        "With an empty query, returns the first `limit` UIDs in sorted order."
    ),
)
def autocomplete_l1_ids(
    q: str = "",
    limit: int = 20,
    state: AppState = Depends(get_app_state),
):
    te_service.ensure_metadata_loaded()

    uids = sorted(state.L1INTACT_LOOKUP.keys())

    if not q:
        return {"query": q, "uids": uids[:limit]}

    q = q.strip()
    matches = [uid for uid in uids if uid.startswith(q)]

    return {"query": q, "uids": matches[:limit]}
