"""Contact decay P(s) and the cooltools cis expected behind every served O/E.

/contacts/decay     per-sample P(s) curves and slopes (or a group median/IQR) for a metadata group or a
                    list of AtlasIDs, with the metadata needed to model batch effects (lab, assay, depth).
/contacts/expected  the raw expected rows (chrom, dist, n_valid, balanced_sum, expected) per sample: the
                    exact denominator of the served O/E (O/E = balanced / expected at that distance).
"""
from __future__ import annotations

from typing import List, Literal

import numpy as np
import polars as pl
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response

from core.cache import cached_json, make_key
from core.errors import internal_error
from core.http_cache import json_with_etag
from core.limits import heavy_semaphore, light_semaphore, run_guarded
from core.responses import MEDIA_TYPES, encode
from services import decay as decay_service
from services.common import filter_group_samples, parse_samples, validate_query_chrom
from state import state

router = APIRouter(tags=["contacts"])

Resolution = Literal["10kbp", "50kbp", "100kbp"]
# Raw expected rows per sample: ~300k (10 kb), ~60k (50 kb), ~30k (100 kb) over all chromosomes.
MAX_EXPECTED_SAMPLES = {"10kbp": 25, "50kbp": 100, "100kbp": 400}


def _split(values) -> list[str]:
    """Repeated and/or comma-separated query values -> one flat list."""
    return [x for v in (values or []) for x in parse_samples(str(v))]


def _chroms(chroms: list[str] | None) -> list[str] | None:
    if not chroms:
        return None
    out = _split(chroms)
    for c in out:
        validate_query_chrom(c)
    return out


def _resolve_ids(atlas_ids, filters: dict, min_cis_contacts) -> list[str]:
    if atlas_ids:
        ids = sorted(dict.fromkeys(_split(atlas_ids)))
        known = set(state.M_main["AtlasID"].to_list()) if state.M_main is not None else set()
        unknown = [a for a in ids if a not in known]
        if unknown:
            raise HTTPException(404, f"Unknown AtlasID(s): {', '.join(unknown[:10])}")
        return ids
    ids = filter_group_samples(**filters, min_cis_contacts=min_cis_contacts, max_samples=None)
    if not ids:
        raise HTTPException(404, "No samples matched the filters")
    return sorted(ids)


def _meta(ids: list[str]) -> dict[str, dict]:
    m = state.M_main
    cols = ["AtlasID"] + [c for c in decay_service.META_COLS if c in m.columns]
    return {r["AtlasID"]: {k: v for k, v in r.items() if k != "AtlasID"}
            for r in m.filter(pl.col("AtlasID").is_in(ids)).select(cols).iter_rows(named=True)}


def _f(x):
    return None if x is None or not np.isfinite(x) else float(x)


@router.get(
    "/decay",
    summary="Contact decay P(s) per sample or for a group",
    description=(
        "P(s) from the cooltools cis expected (ICE-balanced contacts per valid pixel pair, pooled over the "
        "requested chromosomes, normalised to sum 1 over distances >= 2 bins), for a metadata group or a "
        "list of AtlasIDs. No distance cap. Per sample (default): the curve (log-binned unless log_bins=0), "
        "the slopes of log P vs log s over 20-200 kb (10/50 kb only), 0.2-1 Mb, 0.2-2 Mb, 2-10 Mb and "
        "10-50 Mb, and the sample's lineage, cell type, tissue, disease, assay, sample type, lab of origin "
        "and cis depth — lab and assay explain much of the variation in P(s) between samples, so model them "
        "when comparing groups. per_sample=false returns the group median and IQR of P per distance, the "
        "median slopes and n. output=parquet returns the per-sample curves as one long table."
    ),
)
async def contact_decay(
    request: Request,
    resolution: Resolution = Query("100kbp", description="Bin size of the expected table."),
    atlas_ids: List[str] | None = Query(None, description="AtlasIDs (repeat or comma-separated). Overrides the filters."),
    AtlasCellLineage: str | None = Query(None),
    AtlasCellType: str | None = Query(None),
    AtlasTissue: str | None = Query(None),
    DiseaseType: str | None = Query(None),
    CancerType: str | None = Query(None),
    AtlasSampleType: str | None = Query(None),
    min_cis_contacts: float | None = Query(None, ge=0, description="Cis-depth floor; omit or 0 to disable."),
    chroms: List[str] | None = Query(None, description="Chromosomes to pool (default chr1-chr22)."),
    per_sample: bool = Query(True, description="Per-sample curves (true) or a group summary (false)."),
    log_bins: int = Query(10, ge=0, le=50, description="Log-spaced bins per decade; 0 = every distance."),
    output: Literal["json", "parquet"] = Query("json"),
):
    try:
        ch = _chroms(chroms)
        filters = dict(AtlasCellLineage=AtlasCellLineage, AtlasCellType=AtlasCellType, AtlasTissue=AtlasTissue,
                       DiseaseType=DiseaseType, CancerType=CancerType, AtlasSampleType=AtlasSampleType)
        ids = _resolve_ids(atlas_ids, filters, min_cis_contacts)
        sem = light_semaphore if len(ids) <= 50 and resolution != "10kbp" else heavy_semaphore

        def compute():
            pool = decay_service.pooled(ids, resolution, ch)
            if pool.is_empty():
                raise HTTPException(404, "No expected data for these samples at this resolution")
            ps = decay_service.p_of_s(pool, resolution)
            return ps, decay_service.slopes(ps), decay_service.curves(ps, log_bins)

        if output == "parquet":
            ps, sl, cv = await run_guarded(sem, compute)
            meta = _meta(ids)
            rows = []
            for aid, (s, p) in cv.items():
                rows.append(pl.DataFrame({"AtlasID": aid, "s": s, "P": p}))
            long = pl.concat(rows)
            info = pl.DataFrame([{"AtlasID": a, **{k: _f(v) for k, v in sl[a].items()},
                                  **{k: (str(v) if v is not None and k != "total_cis_contacts" else v)
                                     for k, v in meta.get(a, {}).items()}} for a in cv])
            df = long.join(info, on="AtlasID", how="left")
            return Response(content=encode(df, "parquet"), media_type=MEDIA_TYPES["parquet"],
                            headers={"Content-Disposition": f"attachment; filename=hicverse_decay_{resolution}.parquet"})

        key = make_key("contact_decay", {"res": resolution, "ids": ids, "chroms": ch, "per_sample": per_sample,
                                         "log_bins": log_bins})

        async def _compute():
            ps, sl, cv = await run_guarded(sem, compute)
            base = {"resolution": resolution, "chroms": ch or decay_service.AUTOSOMES, "n_samples": len(cv),
                    "slope_ranges_bp": decay_service.SLOPES, "log_bins_per_decade": log_bins}
            if per_sample:
                meta = _meta(ids)
                base["samples"] = [{"AtlasID": a, **meta.get(a, {}), "slopes": {k: _f(v) for k, v in sl[a].items()},
                                    "s": [float(x) for x in cv[a][0]], "P": [float(x) for x in cv[a][1]]}
                                   for a in cv]
            else:
                g = decay_service.group_summary(cv)
                base["group"] = g.to_dict(as_series=False)
                vals = {k: [sl[a][k] for a in sl if sl[a][k] is not None] for k in decay_service.SLOPES}
                base["median_slopes"] = {k: (_f(np.median(v)) if v else None) for k, v in vals.items()}
            return base

        return json_with_etag(request, await cached_json(key, _compute))
    except HTTPException:
        raise
    except Exception as e:
        raise internal_error(e, "contact_decay")


@router.get(
    "/expected",
    summary="Cooltools cis expected per sample (the denominator of the served O/E)",
    description=(
        "Raw rows of the cooltools expected_cis on ICE-balanced contacts: chrom, dist (bins), n_valid (valid "
        "pixel pairs), balanced_sum and expected = balanced_sum / n_valid, for every distance. The served O/E "
        "of a pixel is its balanced value divided by `expected` at its chromosome and distance. Sample caps "
        "per request: 25 at 10 kb, 100 at 50 kb, 400 at 100 kb."
    ),
)
async def contact_expected(
    atlas_ids: List[str] = Query(..., description="AtlasIDs (repeat or comma-separated)."),
    resolution: Resolution = Query("100kbp"),
    chroms: List[str] | None = Query(None, description="Chromosomes (default: all)."),
    output: Literal["json", "parquet"] = Query("parquet"),
):
    try:
        ids = _resolve_ids(atlas_ids, {}, None)
        cap = MAX_EXPECTED_SAMPLES[resolution]
        if len(ids) > cap:
            raise HTTPException(413, f"At most {cap} samples per request at {resolution}")
        ch = _chroms(chroms)
        df = await run_guarded(light_semaphore, decay_service.expected_rows, ids, resolution, ch)
        if df.is_empty():
            raise HTTPException(404, "No expected data for these samples at this resolution")
        headers = ({"Content-Disposition": f"attachment; filename=hicverse_expected_{resolution}.parquet"}
                   if output == "parquet" else {})
        return Response(content=encode(df, output), media_type=MEDIA_TYPES[output], headers=headers)
    except HTTPException:
        raise
    except Exception as e:
        raise internal_error(e, "contact_expected")
