"""
Service routes for querying transposable-element contact profiles.
Currently supports intact LINE-1 elements loaded as state.L1INTACT_LOOKUP.
"""

import polars as pl

from fastapi import APIRouter, HTTPException, Query, Depends
from starlette.concurrency import run_in_threadpool

from state import AppState, get_app_state
from services import pixel_interactions


router = APIRouter(tags=["transposable"])


# --------------------------------------------------
# Metadata sample filtering
# --------------------------------------------------

def filter_samples_from_metadata(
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


# --------------------------------------------------
# Raw intact L1 neighborhood query
# --------------------------------------------------

@router.get(
    "/query_l1intact",
    summary="Query intact LINE-1 contacts",
    description=(
        "Query cis contacts involving the 10kb anchor bin of a specified "
        "intact LINE-1 element across selected samples."
    ),
)
async def query_l1intact(
    uid: str = Query(..., description="Intact LINE-1 UID, e.g. UID-107"),
    samples: str = Query(..., description="Comma-separated AtlasID list"),
    max_bin_distance: int = Query(10),
):
    MAX_BIN_DISTANCE = 500
    MAX_SAMPLES = 50

    sample_list = pixel_interactions.parse_samples(samples)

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

    try:
        chrom, anchor_bins = pixel_interactions.resolve_l1intact_anchor(uid)

        df = await run_in_threadpool(
            pixel_interactions.query_anchor_neighborhood,
            chrom=chrom,
            anchor_bin_ids=anchor_bins,
            samples=sample_list,
            resolution="10kbp",
            max_bin_distance=max_bin_distance,
            values=["KR_OE"],
        )

        return df.to_dicts()

    except HTTPException:
        raise

    except Exception as e:
        raise HTTPException(500, str(e))


# --------------------------------------------------
# Aggregated intact L1 contact profile for frontend
# --------------------------------------------------

@router.get(
    "/query_l1intact_profile",
    summary="Query aggregated intact LINE-1 contact profile",
    description=(
        "Query contacts around an intact LINE-1 element for samples matching "
        "metadata filters and return a median KR_OE profile for frontend visualization."
    ),
)
async def query_l1intact_profile(
    uid: str = Query(..., description="Intact LINE-1 UID, e.g. UID-107"),
    max_bin_distance: int = Query(100),

    AtlasSampleType: str | None = Query(None),
    AtlasCellLineage: str | None = Query(None),
    AtlasCellType: str | None = Query(None),
    DiseaseType: str | None = Query(None),
    CancerType: str | None = Query(None),

    state: AppState = Depends(get_app_state),
):
    MAX_BIN_DISTANCE = 500
    MAX_SAMPLES = 50

    if max_bin_distance > MAX_BIN_DISTANCE:
        raise HTTPException(
            400,
            f"max_bin_distance too large. Max {MAX_BIN_DISTANCE}",
        )

    sample_list = filter_samples_from_metadata(
        state=state,
        AtlasSampleType=AtlasSampleType,
        AtlasCellLineage=AtlasCellLineage,
        AtlasCellType=AtlasCellType,
        DiseaseType=DiseaseType,
        CancerType=CancerType,
    )

    if not sample_list:
        raise HTTPException(
            404,
            "No samples found for selected metadata filters",
        )

    if len(sample_list) > MAX_SAMPLES:
        raise HTTPException(
            400,
            f"Too many matching samples: {len(sample_list)}. Max {MAX_SAMPLES}. "
            "Please add more specific filters.",
        )

    try:
        df = await run_in_threadpool(
            pixel_interactions.query_l1intact_contact_profile,
            uid=uid,
            samples=sample_list,
            max_bin_distance=max_bin_distance,
            value="KR_OE",
        )

        return {
            "uid": uid,
            "feature_type": "L1INTACT",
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
