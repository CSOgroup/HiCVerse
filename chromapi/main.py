"""
chromAPI: A FastAPI application for querying cis contacts across hicVerse samples.

"""
from fastapi import FastAPI
from prometheus_fastapi_instrumentator import Instrumentator

from core.retired_params import reject_retired_params

from contextlib import asynccontextmanager
from core.access_log import access_log_middleware, configure_access_log
from state import state
from routers import (
    annotations,
    metadata,
    files,
    bin_tables,
    exports,
    promoters,
    regions,
    loops,
    compartments,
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
    yield

app = FastAPI(
    lifespan=lifespan,
    title="chromAPI",
    description="API for querying cis contacts across hicVerse samples.",
    version="1.0.0",
    # Swagger/ReDoc are intentionally public — the API is a resource meant to be
    # discovered and used programmatically. (Legacy prod hid these behind APP_MODE;
    # that gating was removed deliberately.)
    docs_url="/api/docs",
    redoc_url="/api/redoc",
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
app.middleware("http")(reject_retired_params)
app.middleware("http")(access_log_middleware)

# Metadata, bin tables, and file downloads
app.include_router(metadata.router, prefix=f"{API_PREFIX}/metadata", tags=["metadata"])
app.include_router(files.router, prefix=f"{API_PREFIX}/files", tags=["files"])
app.include_router(bin_tables.router, prefix=f"{API_PREFIX}/bins", tags=["bins"])
# Reference annotations (genes/cytobands) — shipped as assets, replaces the
# browser's former runtime calls to api.genome.ucsc.edu.
app.include_router(annotations.router, prefix=f"{API_PREFIX}/annotations", tags=["annotations"])

# Compartments 
app.include_router(compartments.router, prefix=f"{API_PREFIX}/compartments", tags=["compartments"])

# HiC endpoints
app.include_router(exports.router, prefix=f"{API_PREFIX}/exports", tags=["exports"])
app.include_router(promoters.router, prefix=f"{API_PREFIX}/promoters", tags=["promoters"])
app.include_router(regions.router, prefix=f"{API_PREFIX}/regions", tags=["regions"])
# Pixel export — metadata-group selected, Parquet only. Two input modes: /region and
# /loops (BEDPE). Sibling of chromosome export under /exports. The internal module is
# still named `loops` for historical reasons.
app.include_router(loops.router, prefix=f"{API_PREFIX}/exports/pixels", tags=["exports"])
app.include_router(transposable.router, prefix=f"{API_PREFIX}/transposable", tags=["transposable"])

# Community sample submissions (SQLite-backed; curator-reviewed)
app.include_router(submissions.router, prefix=f"{API_PREFIX}/submissions", tags=["submissions"])

# Home-page updates feed (file-backed)
app.include_router(updates.router, prefix=f"{API_PREFIX}/updates", tags=["updates"])

# Prometheus metrics at /metrics (per-endpoint rate/errors/latency). Reachable only
# on the internal network — Traefik routes /api, so this is not publicly exposed.
Instrumentator().instrument(app).expose(app, endpoint="/metrics", include_in_schema=False)

@app.get(
    "/api/v1",
    response_model=HealthResponse,
    summary="API health check",
    description="Returns service name and version. Useful for confirming the API is reachable.",
    tags=["metadata"],
)
def api_root():
    return {"status": "ok", "service": "chromAPI", "version": "1.0.0"}
