"""
Endpoints for querying promoter contact profiles and gene name autocomplete.
"""
import polars as pl

from fastapi import APIRouter, HTTPException, Query, Depends

from config import MAX_PIXEL_QUERY_SIZE, MAX_HEATMAP_SAMPLES, MAX_HEATMAP_CELLS
from core.limits import heavy_semaphore, light_semaphore, run_guarded
from core.cache import cached_json, make_key
from core.security import require_read_key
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
    AtlasOrgan: str | None = None,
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
    if AtlasOrgan and "AtlasOrgan" in df.columns:
        df = df.filter(pl.col("AtlasOrgan") == AtlasOrgan)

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
    dependencies=[Depends(require_read_key)],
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

        # Heavy: raw per-sample contacts, up to MAX_PIXEL_QUERY_SIZE samples.
        r = await run_guarded(
            heavy_semaphore,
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
    AtlasOrgan: str | None = Query(None),
    state: AppState = Depends(get_app_state),
):
    MAX_BIN_DISTANCE = 500

    if max_bin_distance > MAX_BIN_DISTANCE:
        raise HTTPException(
            400,
            f"max_bin_distance too large. Max {MAX_BIN_DISTANCE}",
        )

    key = make_key("query_promoter_profile", {
        "gene_id": gene_id,
        "max_bin_distance": max_bin_distance,
        "filters": [AtlasSampleType, AtlasCellLineage, AtlasCellType,
                    DiseaseType, CancerType, AtlasOrgan],
    })

    try:
        async def _compute():
            sample_list = filter_samples_from_metadata(
                state=state,
                AtlasSampleType=AtlasSampleType,
                AtlasCellLineage=AtlasCellLineage,
                AtlasCellType=AtlasCellType,
                DiseaseType=DiseaseType,
                CancerType=CancerType,
                AtlasOrgan=AtlasOrgan,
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
                    "AtlasOrgan": AtlasOrgan,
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
        raise HTTPException(500, str(e))

@router.get(
    "/query_promoter_heatmap",
    summary="Query per-sample promoter contact heatmap",
    description=(
        "Returns per-sample, per-bin log2 KR_OE values for heatmap visualization "
        "with metadata annotations (cell lineage, cell type) per sample."
    ),
    dependencies=[Depends(require_read_key)],
)
async def query_promoter_heatmap(
    gene_id: str = Query(...),
    max_bin_distance: int = Query(50),
    AtlasSampleType: str | None = Query(None),
    AtlasCellLineage: str | None = Query(None),
    AtlasCellType: str | None = Query(None),
    DiseaseType: str | None = Query(None),
    CancerType: str | None = Query(None),
    AtlasOrgan: str | None = Query(None),
    state: AppState = Depends(get_app_state),
):
    MAX_BIN_DISTANCE = 500

    if max_bin_distance > MAX_BIN_DISTANCE:
        raise HTTPException(400, f"max_bin_distance too large. Max {MAX_BIN_DISTANCE}")

    key = make_key("query_promoter_heatmap", {
        "gene_id": gene_id,
        "max_bin_distance": max_bin_distance,
        "filters": [AtlasSampleType, AtlasCellLineage, AtlasCellType,
                    DiseaseType, CancerType, AtlasOrgan],
    })

    try:
        async def _compute():
            sample_list = filter_samples_from_metadata(
                state=state,
                AtlasSampleType=AtlasSampleType,
                AtlasCellLineage=AtlasCellLineage,
                AtlasCellType=AtlasCellType,
                DiseaseType=DiseaseType,
                CancerType=CancerType,
                AtlasOrgan=AtlasOrgan,
            )

            if not sample_list:
                raise HTTPException(404, "No samples found for selected metadata filters")

            if len(sample_list) > MAX_HEATMAP_SAMPLES:
                raise HTTPException(
                    400,
                    f"Too many matching samples: {len(sample_list)}. Max {MAX_HEATMAP_SAMPLES}. "
                    "Please add more specific filters.",
                )

            # Total cells drive both the payload size and the browser's SVG render cost,
            # so bound the product as well as the sample count.
            n_bins = 2 * max_bin_distance + 1
            n_cells = len(sample_list) * n_bins
            if n_cells > MAX_HEATMAP_CELLS:
                max_dist_allowed = max(1, (MAX_HEATMAP_CELLS // len(sample_list) - 1) // 2)
                raise HTTPException(
                    400,
                    f"Heatmap too large: {len(sample_list)} samples x {n_bins} bins "
                    f"= {n_cells:,} cells (max {MAX_HEATMAP_CELLS:,}). "
                    f"Either narrow the filters or reduce max_bin_distance to "
                    f"{max_dist_allowed} or less.",
                )

            # Heavy: per-sample matrix — ~4.4s and a 19.9 MB payload at n=426.
            df = await run_guarded(
                heavy_semaphore,
                promoters.query_promoter_sample_heatmap,
                gene_id=gene_id,
                samples=sample_list,
                max_bin_distance=max_bin_distance,
            )

            if df.is_empty():
                raise HTTPException(404, f"No contacts found for gene '{gene_id}' with the selected filters.")

            meta_cols = [c for c in ["AtlasID", "AtlasCellLineage", "AtlasCellType", "AtlasSampleType",
                                      "DiseaseType", "CancerType", "AtlasOrgan"]
                         if c in state.M_main.columns]
            meta = state.M_main.select(meta_cols).unique(subset=["AtlasID"])
            df = df.join(meta, on="AtlasID", how="left")

            return {
                "gene_id": gene_id,
                "filters": {
                    "AtlasSampleType": AtlasSampleType,
                    "AtlasCellLineage": AtlasCellLineage,
                    "AtlasCellType": AtlasCellType,
                    "DiseaseType": DiseaseType,
                    "CancerType": CancerType,
                    "AtlasOrgan": AtlasOrgan,
                },
                "n_samples": df["AtlasID"].n_unique(),
                "max_bin_distance": max_bin_distance,
                "data": df.to_dicts(),
            }

        return await cached_json(key, _compute)

    except HTTPException:
        raise

    except Exception as e:
        raise HTTPException(500, str(e))


@router.get(
    "/gene_names/autocomplete",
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
