"""
API endpoints for querying genomic region contact interactions and local Hi-C neighborhoods.
"""
from typing import Union, List, Literal
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse, Response

from core.limits import heavy_semaphore, light_semaphore, region_guard, run_guarded
from core.cache import cached_json, make_key
from core.responses import (Columns, HEAVY_NEIGHBORHOOD_CELLS, MAX_NEIGHBORHOOD_CELLS, Output,
                            cached_frame_response, check_cells, encode)
from core.errors import internal_error
from core.security import require_read_key
from utils.parsing import normalize_region_params
from services.region import query_region_contacts, aggregate_region_contacts
from services.common import filter_group_samples, validate_query_chrom
from services import pixel_interactions as pixel_service
from models.pixels import PixelNeighborhoodRequest, PixelNeighborhoodRecord
from models.responses import RegionCompareResponse, RegionContactRecord


def _group_label(**filters: str | None) -> str:
    parts = [v for v in filters.values() if v]
    return " · ".join(parts) if parts else "All samples"

router = APIRouter(tags=["regions"])

# run_guarded now lives in core.limits so every router can share it.


@router.get(
    "/regionSlice",
    response_model=list[RegionContactRecord],
    summary="Query contact interactions for a genomic region",
    description=(
        "Fetch contact interaction data for a genomic region across one or more samples. "
        "`format=long` (default) returns one row per contact (schema below); `format=wide` "
        "returns a pivoted matrix with one dynamic column per AtlasID (returned as-is, "
        "outside this schema). `balanced` / `oe` are null where the bin was masked by "
        "balancing (or the chromosome was not balanced): no value, not zero contacts. "
        "Pixels with no contacts are not stored and so not returned."
    ),
    # Heavy read: UI (same-origin) is exempt; external callers need a key when gating is on.
    dependencies=[Depends(require_read_key)],
)
async def region_query(
    chrom: str,
    start: Union[int, float, str],
    end: Union[int, float, str],
    samples: Union[str, List[str]] = Query(...),
    resolution: Literal["10kbp", "50kbp", "100kbp"] = Query("10kbp"),
    format: Literal["long", "wide"] = Query("long"),
    output: Output = Query(
        "json",
        description="Encoding: json (records, default), columnar ({col: [values]}), ndjson, "
                    "arrow (Arrow IPC stream, zstd) or parquet. arrow / parquet are ~20x smaller "
                    "than json and read directly by pyarrow, polars and R arrow.",
    ),
    columns: Columns = Query(
        "full",
        description="lean drops chrom1/2, end1/2, band_id (derivable from BinID and the bin "
                    "table) and sends balanced / oe as float32, their stored precision.",
    ),
):
    try:
        params = normalize_region_params(start, end, samples)
        # Upper bound of the answer: samples x bin pairs in the square (upper triangle).
        res_bp = {"10kbp": 10_000, "50kbp": 50_000, "100kbp": 100_000}[resolution]
        n_bins = max(1, -(-(int(params["end"]) - int(params["start"])) // res_bp))
        check_cells(len(params["samples"]) * n_bins * (n_bins + 1) // 2, output)

        key = make_key("regionSlice", {
            "chrom": chrom,
            "start": params["start"],
            "end": params["end"],
            "samples": sorted(params["samples"]),
            "resolution": resolution,
            "format": format,
        })

        async def _compute():
            # Cache is checked first (in cached_json), so a hit never takes a slot; small
            # queries (few samples, small window) take a light slot instead of a heavy one.
            result = await run_guarded(
                region_guard(len(params["samples"]), params["start"], params["end"], resolution),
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
            return result

        # Encoded once (Polars / Arrow) and cached as bytes: a hit is a byte copy, not a JSON
        # parse + re-encode. Wide (dynamic per-AtlasID columns) goes through the same path.
        return await cached_frame_response(
            key, _compute, output=output, columns=columns,
            filename=f"regionSlice_{chrom}_{params['start']}_{params['end']}_{resolution}",
        )

    except HTTPException:
        raise
    except Exception as e:
        raise internal_error(e, "regionSlice")


def _group_counts(stats: dict) -> dict:
    """n_samples is the group the medians were taken over: the requested samples minus those
    not balanced on this chromosome. It used to be len(requested), which the medians did
    not use; n_requested / n_unbalanced say how it shrank."""
    return {"n_samples": stats["n_group"], "n_requested": stats["n_requested"],
            "n_unbalanced": stats["n_unbalanced"]}


@router.get(
    "/compare_groups",
    response_model=RegionCompareResponse,
    summary="Compare aggregated Hi-C contacts between two sample groups",
    description=(
        "Aggregate contacts for a genomic region across two independently filtered "
        "groups of samples and return both as log2-median O/E matrices for "
        "split-diamond visualisation."
    ),
    dependencies=[Depends(require_read_key)],
)
async def compare_groups(
    chrom: str = Query(...),
    start: int = Query(...),
    end: int = Query(...),
    resolution: Literal["10kbp", "50kbp", "100kbp"] = Query("50kbp"),
    value_col: Literal["oe", "balanced"] = Query("oe"),
    # Group A filters
    AtlasCellLineage_A: str | None = Query(None),
    AtlasCellType_A: str | None = Query(None),
    AtlasTissue_A: str | None = Query(None),
    DiseaseType_A: str | None = Query(None),
    CancerType_A: str | None = Query(None),
    AtlasSampleType_A: str | None = Query(None),
    # Group B filters
    AtlasCellLineage_B: str | None = Query(None),
    AtlasCellType_B: str | None = Query(None),
    AtlasTissue_B: str | None = Query(None),
    DiseaseType_B: str | None = Query(None),
    CancerType_B: str | None = Query(None),
    AtlasSampleType_B: str | None = Query(None),
    min_cis_contacts: float | None = Query(
        None, ge=0, description="Minimum total cis contacts a sample must have to enter the group. A sequencing-depth floor, applied before the group size cap, so the threshold decides which samples survive rather than being applied to an already-random subset. Omit or 0 to disable."
    ),
):
    validate_query_chrom(chrom)
    try:
        key = make_key("compare_groups", {
            # The median's definition changed (absent pixels = 0, unbalanced samples left
            # out, full grid). Versioned here, not via DATA_VERSION: compose pins that to 1,
            # and bumping it would flush every endpoint's cache for one endpoint's change.
            "median_semantics": 2,
            "chrom": chrom, "start": start, "end": end,
            "resolution": resolution, "value_col": value_col,
            "A": [AtlasCellLineage_A, AtlasCellType_A, AtlasTissue_A,
                  DiseaseType_A, CancerType_A, AtlasSampleType_A],
            "B": [AtlasCellLineage_B, AtlasCellType_B, AtlasTissue_B,
                  DiseaseType_B, CancerType_B, AtlasSampleType_B],
            # It decides which samples enter each group, so it is part of the answer. Left
            # out, a request with a depth floor and one without shared a cache entry and
            # the second got the first's groups -- wrong counts and matrices, no error.
            "min_cis_contacts": min_cis_contacts,
        })

        async def _compute():
            samples_a = filter_group_samples(
                AtlasCellLineage_A, AtlasCellType_A, AtlasTissue_A,
                DiseaseType_A, CancerType_A, AtlasSampleType_A,
                min_cis_contacts=min_cis_contacts,
            )
            samples_b = filter_group_samples(
                AtlasCellLineage_B, AtlasCellType_B, AtlasTissue_B,
                DiseaseType_B, CancerType_B, AtlasSampleType_B,
                min_cis_contacts=min_cis_contacts,
            )

            if not samples_a:
                raise HTTPException(404, "Group A matched no samples")
            if not samples_b:
                raise HTTPException(404, "Group B matched no samples")

            # Two region aggregations, tiered by their combined cost: heavy for real cohorts
            # (throughput is flat past 2 concurrent, p95 degrades ~7x; scripts/loadtest/),
            # light for a handful of samples over a small window.
            (df_a, stats_a), (df_b, stats_b) = await run_guarded(
                region_guard(len(samples_a) + len(samples_b), start, end, resolution),
                lambda: (
                    aggregate_region_contacts(chrom, start, end, samples_a, resolution, value_col),
                    aggregate_region_contacts(chrom, start, end, samples_b, resolution, value_col),
                ),
            )

            return {
                "chrom": chrom,
                "start": start,
                "end": end,
                "resolution": resolution,
                "group_a": {
                    "label": _group_label(
                        lineage=AtlasCellLineage_A, cell_type=AtlasCellType_A,
                        tissue=AtlasTissue_A, disease=DiseaseType_A,
                        cancer=CancerType_A, sample_type=AtlasSampleType_A,
                    ),
                    **_group_counts(stats_a),
                    "filters": {
                        "AtlasCellLineage": AtlasCellLineage_A,
                        "AtlasCellType": AtlasCellType_A,
                        "AtlasTissue": AtlasTissue_A,
                        "DiseaseType": DiseaseType_A,
                        "CancerType": CancerType_A,
                        "AtlasSampleType": AtlasSampleType_A,
                    },
                    "data": df_a.to_dicts() if not df_a.is_empty() else [],
                },
                "group_b": {
                    "label": _group_label(
                        lineage=AtlasCellLineage_B, cell_type=AtlasCellType_B,
                        tissue=AtlasTissue_B, disease=DiseaseType_B,
                        cancer=CancerType_B, sample_type=AtlasSampleType_B,
                    ),
                    **_group_counts(stats_b),
                    "filters": {
                        "AtlasCellLineage": AtlasCellLineage_B,
                        "AtlasCellType": AtlasCellType_B,
                        "AtlasTissue": AtlasTissue_B,
                        "DiseaseType": DiseaseType_B,
                        "CancerType": CancerType_B,
                        "AtlasSampleType": AtlasSampleType_B,
                    },
                    "data": df_b.to_dicts() if not df_b.is_empty() else [],
                },
            }

        return await cached_json(key, _compute)

    except HTTPException:
        raise
    except Exception as e:
        raise internal_error(e, "compare_groups")


@router.post(
    "/pixels/neighborhood",
    response_model=list[PixelNeighborhoodRecord],
    summary="Query local Hi-C neighborhood around one genomic anchor",
    description=(
        "Resolve a genomic anchor to a Hi-C bin at the selected resolution, "
        "then return cis contacts involving that bin within max_bin_distance."
    ),
    # This was the one heavy endpoint with no gate at all — its siblings all carry it.
    dependencies=[Depends(require_read_key)],
)
async def pixel_neighborhood_query(request: PixelNeighborhoodRequest):
    # max_bin_distance bound is enforced by the request model (Field le -> 422). One anchor bin, so the
    # answer holds at most samples x (2D+1) pixels: capped, and tiered heavy above a modest size.
    cells = len(request.samples) * (2 * request.max_bin_distance + 1)
    if cells > MAX_NEIGHBORHOOD_CELLS:
        raise HTTPException(413, f"Up to {cells:,} pixels requested (limit {MAX_NEIGHBORHOOD_CELLS:,}); "
                                 "lower max_bin_distance or the number of samples.")
    try:
        result = await run_guarded(
            heavy_semaphore if cells > HEAVY_NEIGHBORHOOD_CELLS else light_semaphore,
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

        # Encoded by Polars (same records as before), not dict-by-dict on the event loop.
        return Response(content=encode(result, "json"), media_type="application/json")

    except HTTPException:
        raise
    except Exception as e:
        raise internal_error(e, "pixel_neighborhood")
