"""
chromAPI: A FastAPI application for querying cis contacts across hicVerse samples.

"""
from fastapi import FastAPI, Request
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from prometheus_fastapi_instrumentator import Instrumentator

from core.retired_params import reject_retired_params

from contextlib import asynccontextmanager
from core.access_log import access_log_middleware, configure_access_log
from state import state
from routers import (
    annotations,
    jobs,
    metadata,
    files,
    bin_tables,
    exports,
    promoters,
    regions,
    loops,
    compartments,
    contacts,
    transposable,
    submissions,
    updates,
)
from services import submissions as submissions_service
from models.responses import HealthResponse

@asynccontextmanager
async def lifespan(app: FastAPI):
    state.load()
    submissions_service.init_db()
    # Scan watch: drop old flagged series on a timer so each flag yields one alert e-mail.
    import asyncio
    from core.scan_watch import expire_loop
    expiry = asyncio.create_task(expire_loop())
    yield
    expiry.cancel()

app = FastAPI(
    lifespan=lifespan,
    title="chromAPI",
    description="API for querying cis contacts across hicVerse samples.",
    version="1.0.0",
    # Swagger/ReDoc are intentionally public — the API is a resource meant to be
    # discovered and used programmatically. (Legacy prod hid these behind APP_MODE;
    # that gating was removed deliberately.)
    # The two doc pages are mounted below by hand, not here: FastAPI's built-in pages
    # load Swagger UI and ReDoc from cdn.jsdelivr.net, and the production CSP
    # (traefik/dynamic/headers.yml) allows scripts from 'self' and unpkg.com only. The
    # page was served, its bundle was blocked, and /api/docs rendered blank.
    docs_url=None,
    redoc_url=None,
    openapi_url="/api/openapi.json",
    openapi_tags=[
        {"name": "metadata", "description": "Dataset metadata and filtering"},
        {"name": "bins", "description":
            "The canonical bin tables BinIDs index. Responses already carry "
            "chrom/start/end, so these are for building BinIDs yourself — note they are "
            "not reproducible by arithmetic."},
        {"name": "annotations", "description": "Reference annotations (genes, cytobands)"},
        {"name": "files", "description": "Download Hi-C files (.mcool, .hic)"},
        {"name": "exports", "description": "Export chromosome contact maps and pixel/loop contacts"},
        {"name": "promoters", "description": "Promoter contact queries"},
        {"name": "regions", "description": "Generic genomic region queries"},
        {"name": "compartments", "description": "A/B compartment analysis"},
        {"name": "transposable", "description": "Transposable element contact profiles"},
        {"name": "submissions", "description": "Community sample submissions"},
        {"name": "updates", "description": "Home-page updates feed"},
    ],
)
API_PREFIX = "/api/v1"

# Same pages FastAPI would mount, with the assets fetched from unpkg.com — the one
# third-party origin the CSP already trusts (the frontend loads HiGlass from it). Pinned
# to the majors FastAPI itself targets; unpkg resolves them to the latest patch.
_DOCS_CDN = "https://unpkg.com"


@app.get("/api/docs", include_in_schema=False)
async def swagger_ui():
    return get_swagger_ui_html(
        openapi_url=app.openapi_url,
        title=f"{app.title} — Swagger UI",
        swagger_js_url=f"{_DOCS_CDN}/swagger-ui-dist@5/swagger-ui-bundle.js",
        swagger_css_url=f"{_DOCS_CDN}/swagger-ui-dist@5/swagger-ui.css",
        swagger_favicon_url="/favicon.ico",
    )


@app.get("/api/redoc", include_in_schema=False)
async def redoc():
    return get_redoc_html(
        openapi_url=app.openapi_url,
        title=f"{app.title} — ReDoc",
        redoc_js_url=f"{_DOCS_CDN}/redoc@2/bundles/redoc.standalone.js",
        redoc_favicon_url="/favicon.ico",
        with_google_fonts=False,
    )

# One JSON line per request (see core/access_log.py). Registered before the routers
# so it wraps every one of them.
configure_access_log()

# Refuse the query parameter names release 2 retired, rather than silently ignoring them
# and answering over the whole atlas. See core/retired_params.py.
#
# Registered BEFORE the access log on purpose. Starlette wraps middleware so the last
# one added is outermost; registering this after the log made it outer, and its 400s
# returned before the log ever saw the request — so the exact client it exists to
# catch, a saved notebook still sending AtlasOrgan, left no trace. Added first, it sits
# inside the log and those 400s are recorded like any other response.
# Download embargo (core/embargo.py): gated routes raise EmbargoError -> 403 with a JSON notice.
from core.embargo import EmbargoError, embargo_handler  # noqa: E402
app.add_exception_handler(EmbargoError, embargo_handler)

app.middleware("http")(reject_retired_params)

# Every router that selects samples by metadata refuses query parameters its endpoints do not
# declare (core/strict_query.py): a misspelt or unsupported filter is a 400, not a silent
# whole-atlas answer. Retired names above get their specific message first.
from fastapi import Depends  # noqa: E402
from core.strict_query import reject_unknown_query_params  # noqa: E402
STRICT_QUERY = [Depends(reject_unknown_query_params)]
# Scan watch (core/scan_watch.py): registered before the access log so it sits inside it;
# it only observes successful data requests and never changes a response.
from core.scan_watch import scan_watch_middleware  # noqa: E402
app.middleware("http")(scan_watch_middleware)
app.middleware("http")(access_log_middleware)

# Metadata, bin tables, and file downloads
app.include_router(metadata.router, prefix=f"{API_PREFIX}/metadata", tags=["metadata"], dependencies=STRICT_QUERY)
app.include_router(files.router, prefix=f"{API_PREFIX}/files", tags=["files"], dependencies=STRICT_QUERY)
app.include_router(bin_tables.router, prefix=f"{API_PREFIX}/bins", tags=["bins"])
# Reference annotations (genes/cytobands) — shipped as assets, replaces the
# browser's former runtime calls to api.genome.ucsc.edu.
app.include_router(annotations.router, prefix=f"{API_PREFIX}/annotations", tags=["annotations"])

# Compartments 
app.include_router(compartments.router, prefix=f"{API_PREFIX}/compartments", tags=["compartments"], dependencies=STRICT_QUERY)
app.include_router(contacts.router, prefix=f"{API_PREFIX}/contacts", tags=["contacts"], dependencies=STRICT_QUERY)

# HiC endpoints
app.include_router(exports.router, prefix=f"{API_PREFIX}/exports", tags=["exports"], dependencies=STRICT_QUERY)
app.include_router(jobs.router, prefix=f"{API_PREFIX}/jobs", tags=["jobs"])
app.include_router(promoters.router, prefix=f"{API_PREFIX}/promoters", tags=["promoters"], dependencies=STRICT_QUERY)
app.include_router(regions.router, prefix=f"{API_PREFIX}/regions", tags=["regions"], dependencies=STRICT_QUERY)
# Pixel export — metadata-group selected, Parquet only. Two input modes: /region and
# /loops (BEDPE). Sibling of chromosome export under /exports. The internal module is
# still named `loops` for historical reasons.
app.include_router(loops.router, prefix=f"{API_PREFIX}/exports/pixels", tags=["exports"], dependencies=STRICT_QUERY)
from routers import region_annotation as region_annotation_router  # noqa: E402
app.include_router(region_annotation_router.router, prefix=f"{API_PREFIX}/exports/regions", tags=["exports"], dependencies=STRICT_QUERY)
app.include_router(transposable.router, prefix=f"{API_PREFIX}/transposable", tags=["transposable"], dependencies=STRICT_QUERY)

# Community sample submissions (SQLite-backed; curator-reviewed)
app.include_router(submissions.router, prefix=f"{API_PREFIX}/submissions", tags=["submissions"])

# Home-page updates feed (file-backed)
app.include_router(updates.router, prefix=f"{API_PREFIX}/updates", tags=["updates"])

# Prometheus metrics at /metrics (per-endpoint rate/errors/latency). Reachable only
# on the internal network — Traefik routes /api, so this is not publicly exposed.
Instrumentator().instrument(app).expose(app, endpoint="/metrics", include_in_schema=False)


# ---------------------------------------------------------------------------------
# What the public docs show. Everything below still serves — the frontend calls most
# of it — but it is not part of the programmatic-access story yet: either UI plumbing
# (submissions form, home-page feed), a feature still under review (transposable
# elements), or a heavy/legacy route nobody outside has been pointed at. Hidden means
# absent from /api/openapi.json and both doc pages; the route answers as before.
#
# Central rather than include_in_schema=False scattered over the routers, so the
# public surface is one list to read and one commit to change.
# ---------------------------------------------------------------------------------
DOCS_HIDDEN_TAGS = {"transposable", "submissions", "updates"}
DOCS_HIDDEN_PATHS = {
    f"{API_PREFIX}/metadata/fetch_meta",             # legacy whole-table dump; /metadata is the one
    f"{API_PREFIX}/compartments/chrom",              # whole-chromosome matrix, heavy, UI does not use it
    f"{API_PREFIX}/regions/pixels/neighborhood",     # not yet documented for external use
    f"{API_PREFIX}/bins/annotations/{{res}}",        # annotation tables: internal to the UI tracks
    f"{API_PREFIX}/bins/annotations/{{res}}/columns",
    f"{API_PREFIX}/bins/annotations/{{res}}/region",
}


def _public_openapi():
    if app.openapi_schema:
        return app.openapi_schema
    from fastapi.openapi.utils import get_openapi
    schema = get_openapi(
        title=app.title, version=app.version, description=app.description,
        routes=app.routes, tags=app.openapi_tags,
    )
    for path in list(schema["paths"]):
        if path in DOCS_HIDDEN_PATHS:
            del schema["paths"][path]
            continue
        for method in list(schema["paths"][path]):
            if DOCS_HIDDEN_TAGS & set(schema["paths"][path][method].get("tags", [])):
                del schema["paths"][path][method]
        if not schema["paths"][path]:
            del schema["paths"][path]
    schema["tags"] = [t for t in schema.get("tags", []) if t["name"] not in DOCS_HIDDEN_TAGS]
    app.openapi_schema = schema
    return schema


app.openapi = _public_openapi

@app.get(
    "/api/v1",
    response_model=HealthResponse,
    summary="API health check",
    description="Returns service name and version. Useful for confirming the API is reachable.",
    tags=["metadata"],
)
def api_root():
    return {"status": "ok", "service": "chromAPI", "version": "1.0.0"}


@app.get(
    "/api/v1/site/config",
    summary="Deployment settings the web app needs",
    description="Download policy of this deployment: whether file downloads and bulk exports are held "
                "back until publication (DOWNLOADS_EMBARGO / EXPORTS_EMBARGO), the notice to show, "
                "and a contact.",
    tags=["metadata"],
)
def site_config(request: Request):
    from core.embargo import site_config as _site_config
    from core.http_cache import json_with_etag
    return json_with_etag(request, _site_config(), max_age=60)


@app.get("/api/v1/ready", include_in_schema=False)
def api_ready():
    """Readiness: 200 only when queries can be answered — the contact table opens (at its pinned
    version) and the sample-block lookup is loaded. /api/v1 stays a plain liveness check; the Docker
    healthcheck uses this, so a container whose table or lookup failed at startup (which only warns)
    is reported unhealthy instead of serving 500s."""
    from fastapi.responses import JSONResponse
    from state import state
    problems, info = [], {}
    try:
        from services import contacts
        t = contacts.table()
        info = {"contacts_version": t.version(), "normalization": contacts.normalization()}
    except Exception as e:  # noqa: BLE001
        problems.append(f"contact table: {type(e).__name__}: {e}"[:300])
    if not getattr(state, "ID_TO_LINEAGE", None):
        problems.append("sample-block lookup is empty (CONTACTS_SAMPLES unreadable or missing)")
    if getattr(state, "M_main", None) is None or state.M_main.is_empty():
        problems.append("metadata master not loaded")
    if problems:
        return JSONResponse({"status": "not ready", "problems": problems, **info}, status_code=503)
    return {"status": "ready", **info}
