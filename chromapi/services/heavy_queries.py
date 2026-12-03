"""
The heavy interactive queries, as plain synchronous functions of a params dict.

Two callers run exactly this code:
  * the API, synchronously, under its heavy/light semaphore (the default; what scripts get), and
  * the "interactive" Celery queue (tasks.query_job_task), when the caller asks for a job
    (`job=1`): the browser gets a job id at once, polls, and can cancel the work on the server.

Keeping one implementation is the point: a job and a direct call must return the same answer
and share one response-cache entry (the router builds the key; the task writes it).

Errors that belong to the request (no samples matched, heatmap too large, no contacts) are
raised as HTTPException in both paths; the task reports them back with their status code.
"""
from __future__ import annotations

from typing import Any, Callable

from fastapi import HTTPException

from config import MAX_HEATMAP_CELLS
from services import promoters
from services.common import filter_group_samples
from services.region import aggregate_region_contacts

GROUP_FIELDS = ("AtlasCellLineage", "AtlasCellType", "AtlasTissue",
                "DiseaseType", "CancerType", "AtlasSampleType")


def group_label(**filters: str | None) -> str:
    parts = [v for v in filters.values() if v]
    return " · ".join(parts) if parts else "All samples"


def group_counts(stats: dict) -> dict:
    """n_samples is the group the medians were taken over: the requested samples minus those
    not balanced on this chromosome. It used to be len(requested), which the medians did
    not use; n_requested / n_unbalanced say how it shrank."""
    return {"n_samples": stats["n_group"], "n_requested": stats["n_requested"],
            "n_unbalanced": stats["n_unbalanced"]}


# ── compare_groups ────────────────────────────────────────────────────────────

def compare_groups_samples(p: dict) -> tuple[list[str], list[str]]:
    """Both groups' samples from the A / B filters. 404 when either is empty."""
    def pick(side: str) -> list[str]:
        f = p[side]
        return filter_group_samples(*[f.get(k) for k in GROUP_FIELDS],
                                    min_cis_contacts=p.get("min_cis_contacts"))
    samples_a, samples_b = pick("A"), pick("B")
    if not samples_a:
        raise HTTPException(404, "Group A matched no samples")
    if not samples_b:
        raise HTTPException(404, "Group B matched no samples")
    return samples_a, samples_b


def compare_groups_result(p: dict, samples_a: list[str], samples_b: list[str]) -> dict:
    chrom, start, end = p["chrom"], p["start"], p["end"]
    resolution, value_col = p["resolution"], p["value_col"]
    df_a, stats_a = aggregate_region_contacts(chrom, start, end, samples_a, resolution, value_col)
    df_b, stats_b = aggregate_region_contacts(chrom, start, end, samples_b, resolution, value_col)

    def side(f: dict, df, stats) -> dict:
        return {
            "label": group_label(lineage=f.get("AtlasCellLineage"), cell_type=f.get("AtlasCellType"),
                                 tissue=f.get("AtlasTissue"), disease=f.get("DiseaseType"),
                                 cancer=f.get("CancerType"), sample_type=f.get("AtlasSampleType")),
            **group_counts(stats),
            "filters": {k: f.get(k) for k in GROUP_FIELDS},
            "data": df.to_dicts() if not df.is_empty() else [],
        }

    return {"chrom": chrom, "start": start, "end": end, "resolution": resolution,
            "group_a": side(p["A"], df_a, stats_a), "group_b": side(p["B"], df_b, stats_b)}


def compare_groups(p: dict) -> dict:
    """The whole query, for the worker (the API splits it to pick its semaphore in between)."""
    a, b = compare_groups_samples(p)
    return compare_groups_result(p, a, b)


# ── promoter heatmap ──────────────────────────────────────────────────────────

HEATMAP_FILTERS = ("AtlasSampleType", "AtlasCellLineage", "AtlasCellType",
                   "DiseaseType", "CancerType", "AtlasTissue")


def promoter_heatmap(p: dict, master=None) -> dict:
    if master is None:
        from state import state
        master = state.M_main
    f = p["filters"]
    sample_list = filter_group_samples(
        AtlasCellLineage=f.get("AtlasCellLineage"), AtlasCellType=f.get("AtlasCellType"),
        AtlasTissue=f.get("AtlasTissue"), DiseaseType=f.get("DiseaseType"),
        CancerType=f.get("CancerType"), AtlasSampleType=f.get("AtlasSampleType"),
        min_cis_contacts=p.get("min_cis_contacts"), max_samples=None,
    )
    if not sample_list:
        raise HTTPException(404, "No samples found for selected metadata filters")

    # Total cells drive both the payload size and the browser's render cost, so bound the
    # product as well as the sample count.
    max_bin_distance = p["max_bin_distance"]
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

    df = promoters.query_promoter_sample_heatmap(
        gene_id=p["gene_id"], samples=sample_list, max_bin_distance=max_bin_distance)
    if df.is_empty():
        raise HTTPException(404, f"No contacts found for gene '{p['gene_id']}' with the selected filters.")

    meta_cols = [c for c in ["AtlasID", "AtlasCellLineage", "AtlasCellType", "AtlasSampleType",
                              "DiseaseType", "CancerType", "AtlasTissue"] if c in master.columns]
    df = df.join(master.select(meta_cols).unique(subset=["AtlasID"]), on="AtlasID", how="left")
    return {
        "gene_id": p["gene_id"],
        "filters": {k: f.get(k) for k in HEATMAP_FILTERS},
        "n_samples": df["AtlasID"].n_unique(),
        "max_bin_distance": max_bin_distance,
        "data": df.to_dicts(),
    }


# What the interactive queue may run, by name (the task takes a name, never a callable).
JOBS: dict[str, Callable[[dict], Any]] = {
    "compare_groups": compare_groups,
    "promoter_heatmap": promoter_heatmap,
}
