"""
Endpoints for querying intact L1 transposable element contact profiles.
"""
import polars as pl
from fastapi import APIRouter, HTTPException, Query, Depends
from core.limits import light_semaphore, run_guarded

from config import MAX_PIXEL_QUERY_SIZE
from state import AppState, get_app_state
from services import transposable as te_service

router = APIRouter(tags=["transposable"])


def _filter_samples(
    state: AppState,
    AtlasSampleType: str | None = None,
    AtlasCellLineage: str | None = None,
    AtlasCellType: str | None = None,
    DiseaseType: str | None = None,
    CancerType: str | None = None,
) -> list[str]:
    if state.M_main is None:
        raise HTTPException(500, "Metadata is not loaded")
    df = state.M_main
    if AtlasSampleType:
        df = df.filter(pl.col("AtlasSampleType") == AtlasSampleType)
    if AtlasCellLineage:
        df = df.filter(pl.col("AtlasCellLineage") == AtlasCellLineage)
    if AtlasCellType:
        df = df.filter(pl.col("AtlasCellType") == AtlasCellType)
    if DiseaseType:
        df = df.filter(pl.col("DiseaseType") == DiseaseType)
    if CancerType:
        df = df.filter(pl.col("CancerType") == CancerType)
    if "AtlasID" not in df.columns:
        raise HTTPException(500, "Metadata does not contain AtlasID")
    return df["AtlasID"].drop_nulls().unique().to_list()


@router.get(
    "/query_l1intact_profile",
    summary="Query L1INTACT contact profile",
    description=(
        "Query the aggregated contact profile for an intact L1 transposable element "
        "across samples matching optional metadata filters."
    ),
)
async def query_l1intact_profile(
    uid: str = Query(..., description="L1CHARITE intact UID"),
    max_bin_distance: int = Query(100),
    value: str = Query("KR_OE"),
    AtlasSampleType: str | None = Query(None),
    AtlasCellLineage: str | None = Query(None),
    AtlasCellType: str | None = Query(None),
    DiseaseType: str | None = Query(None),
    CancerType: str | None = Query(None),
    state: AppState = Depends(get_app_state),
):
    MAX_BIN_DISTANCE = 500

    if max_bin_distance > MAX_BIN_DISTANCE:
        raise HTTPException(400, f"max_bin_distance too large. Max {MAX_BIN_DISTANCE}")

    sample_list = _filter_samples(
        state=state,
        AtlasSampleType=AtlasSampleType,
        AtlasCellLineage=AtlasCellLineage,
        AtlasCellType=AtlasCellType,
        DiseaseType=DiseaseType,
        CancerType=CancerType,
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
        raise HTTPException(500, str(e))


@router.get(
    "/l1_ids/autocomplete",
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
