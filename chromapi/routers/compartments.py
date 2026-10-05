"""
API endpoints for fetching subcompartment annotations for genomic regions or whole chromosomes.
"""
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response, JSONResponse
from typing import Literal, List

from services import subcomp as comp_service
from services.common import filter_group_samples, validate_query_chrom
from core.limits import heavy_semaphore, light_semaphore, run_guarded
from core.cache import cached_json, make_key
from core.errors import internal_error
from config import MIN_AGGREGATE_SAMPLES
from core.security import require_read_key


from models.responses import RankProfileResponse, RankCompareResponse, SubcompRecord

router = APIRouter(tags=["compartments"])


def _require_cohort(n: int, label: str = "cohort") -> None:
    """Refuse to summarise fewer than MIN_AGGREGATE_SAMPLES samples.

    A mean over a cohort of one is that sample's data. The Calder calls are embargoed
    until publication (see config.MIN_AGGREGATE_SAMPLES), and the filters here are
    expressive enough to reach a cohort of one, so the aggregate endpoints need a floor
    or the per-sample embargo is decorative.
    """
    if n < MIN_AGGREGATE_SAMPLES:
        raise HTTPException(
            400,
            f"{label} too small to aggregate: {n} sample(s), minimum "
            f"{MIN_AGGREGATE_SAMPLES}. Subcompartment data is released per sample on "
            f"publication; until then only cohort summaries are served. Broaden the filters.",
        )

# ---------- Region (window query) ----------
@router.get(
    "/region",
    response_model=list[SubcompRecord],
    summary="Fetch subcompartment data for a genomic region",
    description=(
        "Returns subcompartment annotations for one or more samples within a "
        "specified genomic window. `format=long` (default) returns one row per "
        "sample/bin (schema below); `format=wide` returns a pivoted matrix with one "
        "dynamic column per AtlasID (returned as-is, outside this schema)."
    ),
    response_description="Subcompartment records for the requested genomic interval.",
    # Per-sample Calder calls, served from the parquet DB — the same data the embargoed
    # cold/v2/subcomp/*.bed.gz files hold, windowed. Gating the files and not this would
    # close one door to the same room. The web UI (IGV subcompartment track) is
    # same-origin exempt and unaffected.
    dependencies=[Depends(require_read_key)],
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
    validate_query_chrom(chrom)
    # Light: bounded region slice of subcompartment calls.
    df = await run_guarded(
        light_semaphore,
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
        # Pivoted matrix (dynamic per-AtlasID columns) — return as-is, bypassing the
        # long-format response_model.
        df = comp_service.pivot_to_matrix(df)
        return JSONResponse(content=df.to_dicts())

    return df.to_dicts()


# ---------- Whole chromosome ----------
@router.get(
    "/chrom",
    response_model=list[SubcompRecord],
    summary="Fetch whole-chromosome subcompartment matrix",
    description=(
        "Returns subcompartment data for an entire chromosome at the selected "
        "resolution. `format=json` (default) returns long rows (schema below); "
        "`format=csv` downloads a CSV file (returned as-is)."
    ),
    response_description="Whole-chromosome subcompartment matrix.",
    dependencies=[Depends(require_read_key)],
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
    validate_query_chrom(chrom)
    # Heavy: whole-chromosome matrix across all samples.
    df = await run_guarded(
        heavy_semaphore,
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


def _rank_label(**filters: str | None) -> str:
    parts = [v for v in filters.values() if v]
    return " · ".join(parts) if parts else "All samples"


@router.get(
    "/rank_profile",
    response_model=RankProfileResponse,
    summary="Aggregated compartment rank profile for a sample group (whole chromosome)",
    description=(
        "Mean ± std compartment rank (Calder) per bin across a filtered sample group, "
        "optionally restricted to a genomic window. Returns one profile for line+band "
        "visualisation."
    ),
)
async def rank_profile(
    chrom: str = Query(...),
    resolution: Literal["10kbp", "50kbp"] = Query("50kbp"),
    start: int | None = Query(None, description="Region start bp (optional, defaults to whole chromosome)"),
    end: int | None = Query(None, description="Region end bp (optional)"),
    AtlasCellLineage: str | None = Query(None),
    AtlasCellType: str | None = Query(None),
    AtlasTissue: str | None = Query(None),
    DiseaseType: str | None = Query(None),
    CancerType: str | None = Query(None),
    AtlasSampleType: str | None = Query(None),
    min_cis_contacts: float | None = Query(
        None, ge=0, description="Minimum total cis contacts a sample must have to enter the group. A sequencing-depth floor, applied before the group size cap so the threshold decides which samples survive rather than being applied to an already-random subset. Omit or 0 to disable."
    ),
):
    # Before the sample filter: a chrY request with no matching samples used to be
    # answered "No samples matched", which is not the thing wrong with it.
    validate_query_chrom(chrom)
    try:
        key = make_key("rank_profile", {
            "chrom": chrom, "resolution": resolution, "start": start, "end": end,
            "filters": [AtlasCellLineage, AtlasCellType, AtlasTissue,
                        DiseaseType, CancerType, AtlasSampleType],
            # Part of the key, not just the query: without it a thresholded request
            # and an unthresholded one hash alike and serve each other's cached result.
            "min_cis_contacts": min_cis_contacts,
        })

        async def _compute():
            samples = filter_group_samples(
                AtlasCellLineage, AtlasCellType, AtlasTissue, DiseaseType, CancerType, AtlasSampleType,
                min_cis_contacts=min_cis_contacts,
            )
            if not samples:
                raise HTTPException(404, "No samples matched the filters")
            _require_cohort(len(samples))

            # Light: ~0.9s and ~400 KB even at n=426.
            df, n_matched = await run_guarded(
                light_semaphore,
                lambda: comp_service.aggregate_rank_profile(samples, chrom, resolution, start, end)
            )

            if n_matched == 0:
                raise HTTPException(
                    404,
                    "No subcompartment data found for matching samples at this resolution.",
                )

            return {
                "chrom": chrom,
                "resolution": resolution,
                "label": _rank_label(
                    lineage=AtlasCellLineage, cell_type=AtlasCellType, tissue=AtlasTissue,
                    disease=DiseaseType, cancer=CancerType, sample_type=AtlasSampleType,
                ),
                "n_samples": len(samples),
                "n_matched": n_matched,
                "data": df.to_dicts() if not df.is_empty() else [],
            }

        return await cached_json(key, _compute)

    except HTTPException:
        raise
    except Exception as e:
        raise internal_error(e, "rank_profile")


@router.get(
    "/compare_rank",
    response_model=RankCompareResponse,
    summary="Compare mean compartment rank profiles between two sample groups",
    description=(
        "Compute mean ± std compartment rank (Calder) over a genomic window for "
        "two independently filtered sample groups. Returns one profile per group "
        "for line+band visualisation."
    ),
)
async def compare_rank(
    chrom: str = Query(...),
    resolution: Literal["10kbp", "50kbp"] = Query("50kbp"),
    AtlasCellLineage_A: str | None = Query(None),
    AtlasCellType_A: str | None = Query(None),
    AtlasTissue_A: str | None = Query(None),
    DiseaseType_A: str | None = Query(None),
    CancerType_A: str | None = Query(None),
    AtlasSampleType_A: str | None = Query(None),
    AtlasCellLineage_B: str | None = Query(None),
    AtlasCellType_B: str | None = Query(None),
    AtlasTissue_B: str | None = Query(None),
    DiseaseType_B: str | None = Query(None),
    CancerType_B: str | None = Query(None),
    AtlasSampleType_B: str | None = Query(None),
    min_cis_contacts: float | None = Query(
        None, ge=0, description="Minimum total cis contacts a sample must have to enter the group. A sequencing-depth floor, applied before the group size cap so the threshold decides which samples survive rather than being applied to an already-random subset. Omit or 0 to disable."
    ),
):
    validate_query_chrom(chrom)
    try:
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
        # Both groups, independently: a large group A does not license a group B of one,
        # and differencing the two is the obvious way to isolate a single sample.
        _require_cohort(len(samples_a), "Group A")
        _require_cohort(len(samples_b), "Group B")

        # Light: two rank profiles.
        (df_a, n_matched_a), (df_b, n_matched_b) = await run_guarded(
            light_semaphore,
            lambda: (
                comp_service.aggregate_rank_profile(samples_a, chrom, resolution),
                comp_service.aggregate_rank_profile(samples_b, chrom, resolution),
            )
        )

        if n_matched_a == 0 and n_matched_b == 0:
            raise HTTPException(
                404,
                "No subcompartment data found for any sample in either group at this resolution.",
            )

        return {
            "chrom": chrom,
            "resolution": resolution,
            "group_a": {
                "label": _rank_label(
                    lineage=AtlasCellLineage_A, cell_type=AtlasCellType_A,
                    tissue=AtlasTissue_A, disease=DiseaseType_A,
                    cancer=CancerType_A, sample_type=AtlasSampleType_A,
                ),
                "n_samples": len(samples_a),
                "n_matched": n_matched_a,
                "data": df_a.to_dicts() if not df_a.is_empty() else [],
            },
            "group_b": {
                "label": _rank_label(
                    lineage=AtlasCellLineage_B, cell_type=AtlasCellType_B,
                    tissue=AtlasTissue_B, disease=DiseaseType_B,
                    cancer=CancerType_B, sample_type=AtlasSampleType_B,
                ),
                "n_samples": len(samples_b),
                "n_matched": n_matched_b,
                "data": df_b.to_dicts() if not df_b.is_empty() else [],
            },
        }

    except HTTPException:
        raise
    except Exception as e:
        raise internal_error(e, "compare_rank")

