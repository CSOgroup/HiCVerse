from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from core.cache import cached_json, make_key
from core.http_cache import json_with_etag
from core.limits import light_semaphore, run_guarded
from services import metadata as meta
from services.common import check_filter_value

router = APIRouter(tags=["metadata"])

# These are the most-requested endpoints in the app — every page load reads the
# master table — and they were the only ones doing real work outside both the cache
# and the concurrency guards.
#
# A long TTL is safe here where it would not be for the query endpoints: the table
# only changes when a release is published, and cache keys are namespaced by
# DATA_VERSION (see core/cache.py), so a release bump invalidates every key anyway.
METADATA_TTL = 24 * 60 * 60


def _embargo_key() -> dict:
    """Part of every metadata cache key: under the download embargo the payload omits
    embargoed columns (services/metadata.py), so the two variants must not share a key."""
    import config
    return {"embargo": bool(config.DOWNLOADS_EMBARGO)}


@router.get(
    "",
    summary="List all available Hi-C maps",
    description="Return the full metadata table as a JSON array, one object per sample.",
)
async def list_maps(request: Request):
    # The guard sits inside _compute so a cache hit never consumes a query slot.
    async def _compute():
        return await run_guarded(light_semaphore, meta.list_maps_service)

    # ETag + 5 min browser cache: every page load used to download the whole table again.
    return json_with_etag(request, await cached_json(make_key("metadata_list", _embargo_key()), _compute, ttl=METADATA_TTL))


@router.get(
    "/filter",
    summary="Filter Hi-C maps by metadata fields",
    description=(
        "Return the samples matching the given metadata filters (all optional; none returns every sample). "
        "Column-name filters — AtlasCellLineage, AtlasCellType, AtlasTissue, DiseaseType, CancerType, "
        "AtlasSampleType, Assay — match exactly, the same names and semantics as every other cohort "
        "endpoint; an unknown value answers 400 with the valid values. The short names cell_type, tissue, "
        "assay and disease are kept for compatibility: case-insensitive substring matches on AtlasCellType, "
        "AtlasTissue, Assay and DiseaseType. Giving a short name and its column name with different values "
        "is a 400. min_cis_contacts applies the usual cis-depth floor. Unknown query parameters answer 400."
    ),
)
async def filter_maps(
    AtlasCellLineage: str | None = Query(None, description="Exact match, e.g. Lymphoid."),
    AtlasCellType: str | None = Query(None, description="Exact match, e.g. B-cell."),
    AtlasTissue: str | None = Query(None, description="Exact match, e.g. Blood."),
    DiseaseType: str | None = Query(None, description="Exact match, e.g. Healthy."),
    CancerType: str | None = Query(None, description="Exact match."),
    AtlasSampleType: str | None = Query(None, description="Exact match, e.g. Cell line."),
    Assay: str | None = Query(None, description="Exact match, e.g. insituHi-C."),
    min_cis_contacts: float | None = Query(None, ge=0, description="Cis-depth floor; omit or 0 to disable."),
    cell_type: str | None = Query(None, description="Compatibility alias: case-insensitive substring of AtlasCellType."),
    tissue: str | None = Query(None, description="Compatibility alias: case-insensitive substring of AtlasTissue."),
    assay: str | None = Query(None, description="Compatibility alias: case-insensitive substring of Assay."),
    disease: str | None = Query(None, description="Compatibility alias: case-insensitive substring of DiseaseType."),
):
    exact = {"AtlasCellLineage": AtlasCellLineage, "AtlasCellType": AtlasCellType, "AtlasTissue": AtlasTissue,
             "DiseaseType": DiseaseType, "CancerType": CancerType, "AtlasSampleType": AtlasSampleType,
             "Assay": Assay}
    for alias, column, value in (("cell_type", "AtlasCellType", cell_type), ("tissue", "AtlasTissue", tissue),
                                 ("assay", "Assay", assay), ("disease", "DiseaseType", disease)):
        full = exact[column]
        if value and full and value.lower() != full.lower():
            raise HTTPException(400, f"Conflicting filters: {alias}={value!r} and {column}={full!r}. "
                                     f"Use one of them ({column} matches exactly; {alias} is a substring alias).")
    for column, value in exact.items():
        if value:
            check_filter_value(column, value)

    params = {"cell_type": cell_type, "tissue": tissue, "assay": assay, "disease": disease,
              "exact": exact, "min_cis_contacts": min_cis_contacts}

    async def _compute():
        return await run_guarded(
            light_semaphore,
            meta.filter_maps_service,
            cell_type,
            tissue,
            assay,
            disease,
            exact,
            min_cis_contacts,
        )

    result = await cached_json(make_key("metadata_filter", {**params, **_embargo_key()}), _compute, ttl=METADATA_TTL)
    return JSONResponse(result)


@router.get(
    "/fetch_meta",
    summary="Fetch master metadata table.",
    description=(
        "Fetch the master metadata table containing information about all "
        "available maps. This includes details such as Atlas ID, cell type, "
        "tissue, assay, and disease status. The metadata is returned as a JSON "
        "array of objects, where each object represents a map and its "
        "associated metadata fields."
    ),
)
async def fetch_metadata(request: Request):
    async def _compute():
        return await run_guarded(light_semaphore, meta.fetch_maps_metadata)

    return json_with_etag(request, await cached_json(make_key("metadata_fetch", _embargo_key()), _compute, ttl=METADATA_TTL))


@router.get(
    "/source",
    summary="Where the served metadata comes from",
    description="The release folder the sample table and file manifest were loaded from, and whether they "
                "came from the store or from the local backup (store unreachable at startup).",
)
def metadata_source():
    from config import META_MASTER, META_URI
    from core import release_meta
    if not META_URI:
        return {"uri": str(META_MASTER), "source": "local", "release": None, "files": {}}
    return dict(release_meta.STATUS)
