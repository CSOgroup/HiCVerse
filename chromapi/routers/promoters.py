"""
Service for querying promoter contacts at high resolution.
"""
import os
import json
from pathlib import Path

import polars as pl

from fastapi import APIRouter, HTTPException, Query, Depends
from starlette.concurrency import run_in_threadpool

from config import MAX_PIXEL_QUERY_SIZE
from state import AppState, get_app_state, state
from services import promoters


router = APIRouter(tags=["promoters"])

# MOVE to utils or something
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

    sample_list = promoters.parse_samples(samples)

    if not sample_list:
        raise HTTPException(400, "No samples provided")

    if len(sample_list) > MAX_PIXEL_QUERY_SIZE:
        raise HTTPException(
            400,
            f"Too many samples. Max {MAX_PIXEL_QUERY_SIZE}.",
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

@router.get(
    "/query_promoter_profile",
    summary="Query aggregated promoter contact profile",
    description=(
        "Query promoter contacts for samples matching metadata filters "
        "and return a median KR_OE profile for frontend visualization."
    ),
)
async def query_promoter_profile(
        gene_id: str = Query(...),
        max_bin_distance: int = Query(100),

    AtlasSampleType: str | None = Query(None),
    AtlasCellLineage: str | None = Query(None),
    AtlasCellType: str | None = Query(None),
    DiseaseType: str | None = Query(None),
    CancerType: str | None = Query(None),

    state: AppState = Depends(get_app_state),
):
    MAX_BIN_DISTANCE = 500

    if max_bin_distance > MAX_BIN_DISTANCE:
        raise HTTPException(
            400,
            f"max_bin_distance too large. Max {MAX_BIN_DISTANCE}",
        )
    ## update sample list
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

    if len(sample_list) > MAX_PIXEL_QUERY_SIZE:
        raise HTTPException(
            400,
            f"Too many matching samples: {len(sample_list)}. Max {MAX_PIXEL_QUERY_SIZE}. "
            "Please add more specific filters.",
        )

    try:
        df = await run_in_threadpool(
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

# routers/promoters.py
@router.get("/gene_names/autocomplete")
def autocomplete_genes(q: str = "", limit: int = 20):
    promoters.ensure_metadata_loaded()
    
    q = q.strip().upper()
    genes = state.PROMOTER_GENES

    if not q:
        return {"query": q, "genes": genes[:limit]}

    matches = [
        gene for gene in genes
        if gene.upper().startswith(q)
    ]

    return {
        "query": q,
        "genes": matches[:limit],
    }

# TODO: add endpoint for returning promoter contact profiles for
#multiple genes in one query, to power the heatmap visualization in
#the frontend. This will be similar to the above endpoint but will
#take a list of gene_ids and return a combined dataframe with an
#additional "gene_id" column, which the frontend can then pivot into a
#heatmap format.  async def query_promoter_profile_heatmap()
