"""
Parameter grids for the chromAPI load test.

Cohort filters are derived from the *live* /api/v1/metadata response rather than
hardcoded, so the harness stays valid as the atlas grows (794 -> ~1050).

Region sweeps straddle MAX_REGION_SIZE_BY_RESOLUTION (200 bins per resolution).
Cohort sweeps run up to ~1,000 samples: MAX_GROUP_SAMPLES now defaults to the whole
atlas (config.MAX_PIXEL_QUERY_SIZE), so whole-atlas groups are a real request.
"""
from __future__ import annotations

from collections import Counter
from typing import Any

# --- Axes -------------------------------------------------------------------

# Region sizes in bp, per resolution. Top of each list == the server cap.
REGION_SWEEP_BP: dict[str, list[int]] = {
    "10kbp": [200_000, 500_000, 1_000_000, 2_000_000],
    "50kbp": [1_000_000, 2_500_000, 5_000_000, 10_000_000],
    "100kbp": [2_000_000, 5_000_000, 10_000_000, 20_000_000],
}

COHORT_TARGETS = [5, 25, 100, 300, 600, 1000]

# Metadata fields usable as single-field cohort filters.
COHORT_FIELDS = ["AtlasCellLineage", "DiseaseType", "AtlasSampleType", "AtlasTissue"]

# Mirrors chromapi MAX_GROUP_SAMPLES; None = whole atlas (the default since it follows
# ATLAS_SIZE). Set it if the server runs with MAX_PIXEL_QUERY_SIZE overridden.
MAX_GROUP_SAMPLES: int | None = None

DEFAULT_CHROM = "chr1"
DEFAULT_REGION_START = 10_000_000
DEFAULT_RESOLUTION = "50kbp"
DEFAULT_GENE = "BRCA1"
DEFAULT_MAX_BIN_DISTANCE = 100


# --- Cohort construction ----------------------------------------------------

def _candidates(rows: list[dict]) -> list[tuple[str, dict, int]]:
    """All single-field cohort filters available in the metadata, with sizes."""
    out: list[tuple[str, dict, int]] = [("all", {}, len(rows))]
    for field in COHORT_FIELDS:
        counts = Counter((r.get(field) or "").strip() for r in rows)
        for value, n in counts.items():
            if not value:
                continue
            out.append((f"{field}={value}", {field: value}, n))
    return out


def build_cohorts(rows: list[dict], targets: list[int] | None = None) -> list[dict]:
    """Pick real metadata filters whose sample counts land near each target size."""
    targets = targets or COHORT_TARGETS
    cands = _candidates(rows)
    picked: dict[str, dict] = {}

    for target in targets:
        # Nearest by absolute distance; prefer the smaller/simpler filter on ties.
        label, filters, n = min(cands, key=lambda c: (abs(c[2] - target), c[2]))
        key = repr(sorted(filters.items()))
        if key in picked:
            continue
        picked[key] = {
            "label": label,
            "filters": filters,
            "n": n,
            # what the server will actually scan, after the cap
            "n_effective": n if MAX_GROUP_SAMPLES is None else min(n, MAX_GROUP_SAMPLES),
            "target": target,
        }

    return sorted(picked.values(), key=lambda c: c["n_effective"])


def pick_contrast(rows: list[dict], exclude: dict) -> dict:
    """A second, different cohort to serve as group B in compare_groups."""
    for label, filters, n in sorted(_candidates(rows), key=lambda c: -c[2]):
        if filters and filters != exclude and n >= 5:
            return {"label": label, "filters": filters, "n": n}
    return {"label": "all", "filters": {}, "n": len(rows)}


def _suffix(filters: dict, suffix: str) -> dict:
    return {f"{k}_{suffix}": v for k, v in filters.items()}


def _mid(seq: list) -> Any:
    return seq[len(seq) // 2]


# --- Scenario construction --------------------------------------------------

def _scen(name: str, path: str, params: dict, meta: dict, method: str = "GET",
          json_body: dict | None = None) -> dict:
    return {
        "name": name, "method": method, "path": path,
        "params": params, "json": json_body, "meta": meta,
    }


def build_scenarios(rows: list[dict], full: bool = False) -> list[dict]:
    """
    Build the scenario list.

    By default we sweep one axis at a time (region at a fixed mid cohort, cohort
    at a fixed mid region). That isolates each axis and is far cheaper than the
    full cross product. Pass full=True for the cross product.
    """
    cohorts = build_cohorts(rows)
    mid_cohort = cohorts[len(cohorts) // 2]
    contrast = pick_contrast(rows, mid_cohort["filters"])
    scens: list[dict] = []

    # 0. Light control — must stay flat while heavy endpoints are hammered.
    scens.append(_scen("control_metadata", "/api/v1/metadata", {},
                       {"kind": "control"}))

    # 1. compare_groups — region sweep at fixed cohort
    for res, sizes in REGION_SWEEP_BP.items():
        for size in sizes:
            a = mid_cohort
            params = {
                "chrom": DEFAULT_CHROM,
                "start": DEFAULT_REGION_START,
                "end": DEFAULT_REGION_START + size,
                "resolution": res,
                **_suffix(a["filters"], "A"),
                **_suffix(contrast["filters"], "B"),
            }
            scens.append(_scen(
                f"compare_region_{res}_{size // 1_000_000 or size // 1000}",
                "/api/v1/regions/compare_groups", params,
                {"kind": "region_sweep", "resolution": res, "region_bp": size,
                 "cohort": a["label"], "cohort_n": a["n_effective"]},
            ))

    # 2. compare_groups — cohort sweep at fixed mid region
    res = DEFAULT_RESOLUTION
    size = _mid(REGION_SWEEP_BP[res])
    for c in cohorts:
        params = {
            "chrom": DEFAULT_CHROM,
            "start": DEFAULT_REGION_START,
            "end": DEFAULT_REGION_START + size,
            "resolution": res,
            **_suffix(c["filters"], "A"),
            **_suffix(contrast["filters"], "B"),
        }
        scens.append(_scen(
            f"compare_cohort_n{c['n_effective']}",
            "/api/v1/regions/compare_groups", params,
            {"kind": "cohort_sweep", "resolution": res, "region_bp": size,
             "cohort": c["label"], "cohort_n": c["n_effective"]},
        ))

    # 3. Promoter profile + heatmap — cohort sweep
    for c in cohorts:
        base = {"gene_id": DEFAULT_GENE,
                "max_bin_distance": DEFAULT_MAX_BIN_DISTANCE, **c["filters"]}
        meta = {"kind": "cohort_sweep", "cohort": c["label"],
                "cohort_n": c["n_effective"], "gene": DEFAULT_GENE}
        scens.append(_scen(f"promoter_profile_n{c['n_effective']}",
                           "/api/v1/promoters/query_promoter_profile",
                           dict(base), dict(meta)))
        scens.append(_scen(f"promoter_heatmap_n{c['n_effective']}",
                           "/api/v1/promoters/query_promoter_heatmap",
                           dict(base), dict(meta)))

    # 4. Compartment rank profile (whole chromosome) — cohort sweep
    for c in cohorts:
        scens.append(_scen(
            f"rank_profile_n{c['n_effective']}",
            "/api/v1/compartments/rank_profile",
            {"chrom": DEFAULT_CHROM, "resolution": DEFAULT_RESOLUTION, **c["filters"]},
            {"kind": "cohort_sweep", "cohort": c["label"],
             "cohort_n": c["n_effective"]},
        ))

    if full:
        for res, sizes in REGION_SWEEP_BP.items():
            for size in sizes:
                for c in cohorts:
                    params = {
                        "chrom": DEFAULT_CHROM, "start": DEFAULT_REGION_START,
                        "end": DEFAULT_REGION_START + size, "resolution": res,
                        **_suffix(c["filters"], "A"),
                        **_suffix(contrast["filters"], "B"),
                    }
                    scens.append(_scen(
                        f"cross_{res}_{size}_{c['n_effective']}",
                        "/api/v1/regions/compare_groups", params,
                        {"kind": "cross", "resolution": res, "region_bp": size,
                         "cohort": c["label"], "cohort_n": c["n_effective"]},
                    ))

    return scens


def heavy_scenario(rows: list[dict]) -> dict:
    """The scenario used for the concurrency sweep (largest cohort, largest region)."""
    cohorts = build_cohorts(rows)
    biggest = cohorts[-1]
    contrast = pick_contrast(rows, biggest["filters"])
    res = DEFAULT_RESOLUTION
    size = REGION_SWEEP_BP[res][-1]
    return _scen(
        "concurrency_compare_groups", "/api/v1/regions/compare_groups",
        {"chrom": DEFAULT_CHROM, "start": DEFAULT_REGION_START,
         "end": DEFAULT_REGION_START + size, "resolution": res,
         **_suffix(biggest["filters"], "A"), **_suffix(contrast["filters"], "B")},
        {"kind": "concurrency", "resolution": res, "region_bp": size,
         "cohort": biggest["label"], "cohort_n": biggest["n_effective"]},
    )


def export_scenario(atlas_ids: list[str]) -> dict:
    """Async Celery job: chromosome export (low repetition — it's expensive)."""
    return _scen(
        "export_chromosome", "/api/v1/exports/chromosome", {},
        {"kind": "async_job", "n_samples": len(atlas_ids)},
        method="POST",
        json_body={"resolution": "50kbp", "chrom": DEFAULT_CHROM,
                   "atlas_ids": atlas_ids, "values": ["KR_OE"]},
    )
