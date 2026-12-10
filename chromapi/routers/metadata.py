from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse

from core.cache import cached_json, make_key
from core.http_cache import json_with_etag
from core.limits import light_semaphore, run_guarded
from services import metadata as meta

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
        "Return the subset of samples matching the provided metadata filters. "
        "All parameters are optional; omitting a parameter returns all values for that field. "
        "Filters are applied as case-insensitive substring matches."
    ),
)
async def filter_maps(
    cell_type: str | None = Query(None),
    tissue: str | None = Query(None),
    assay: str | None = Query(None),
    disease: str | None = Query(None),
):
    params = {"cell_type": cell_type, "tissue": tissue, "assay": assay, "disease": disease}

    async def _compute():
        return await run_guarded(
            light_semaphore,
            meta.filter_maps_service,
            cell_type,
            tissue,
            assay,
            disease,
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
