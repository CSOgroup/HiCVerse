"""
chromAPI: A FastAPI application for querying cis contacts across hicVerse samples.

"""
import os
from fastapi import FastAPI

from contextlib import asynccontextmanager
from state import state
from routers import (
    metadata,
    files,
    bin_tables,
    exports,
    promoters,
    regions,
    loops,
    compartments,
    transposable,
)

@asynccontextmanager
async def lifespan(app: FastAPI):
    state.load()
    yield

## what is lifesapn?
APP_MODE = os.getenv("APP_MODE", "development")
IS_PROD = APP_MODE == "production"

app = FastAPI(
    lifespan=lifespan,
    title="chromAPI",
    description="API for querying cis contacts across hicVerse samples.",
    version="1.0.0",
    docs_url=None if IS_PROD else "/api/docs",
    redoc_url=None if IS_PROD else "/api/redoc",
    openapi_url=None if IS_PROD else "/api/openapi.json",
    openapi_tags=[
        {"name": "metadata", "description": "Dataset metadata and filtering"},
        {"name": "files", "description": "Download Hi-C files (.mcool, .hic)"},
        {"name": "exports", "description": "Export custom chromosome contact maps"},
        {"name": "loops", "description": "Loop-level queries and annotation"},
        {"name": "promoters", "description": "Promoter contact queries"},
        {"name": "regions", "description": "Generic genomic region queries"},
        {"name": "compartments", "description": "A/B compartment analysis"},
        {"name": "transposable", "description": "Transposable element contact profiles"},
    ],
)

# app = FastAPI(
#     lifespan=lifespan,
#     title="chromAPI",
#     description="API for querying cis contacts across hicVerse samples.",
#     version="1.0.0",
#     docs_url="/api/docs",
#     redoc_url="/api/redoc",
#     openapi_url="/api/openapi.json",
#     openapi_tags=[
#         {"name": "metadata", "description": "Dataset metadata and filtering"},
#         {"name": "files", "description": "Download Hi-C files (.mcool, .hic)"},
#         {"name": "exports", "description": "Export custom chromosome contact maps"},
#         {"name": "loops", "description": "Loop-level queries and annotation"},
#         {"name": "promoters", "description": "Promoter contact queries"},
#         {"name": "regions", "description": "Generic genomic region queries"},
#         {"name": "compartments", "description": "A/B compartment analysis"},
#         {"name": "transposable", "description": "Transposable element contact profiles"},    
#     ],
# )


API_PREFIX = "/api/v1"

# Metadata, bin tables, and file downloads
app.include_router(metadata.router, prefix=f"{API_PREFIX}/metadata", tags=["metadata"])
app.include_router(files.router, prefix=f"{API_PREFIX}/files", tags=["files"])
app.include_router(bin_tables.router, prefix=f"{API_PREFIX}/bins", tags=["bins"])

# Compartments 
app.include_router(compartments.router, prefix=f"{API_PREFIX}/compartments", tags=["compartments"])

# HiC endpoints
app.include_router(exports.router, prefix=f"{API_PREFIX}/exports", tags=["exports"])
app.include_router(promoters.router, prefix=f"{API_PREFIX}/promoters", tags=["promoters"])
app.include_router(regions.router, prefix=f"{API_PREFIX}/regions", tags=["regions"])
app.include_router(loops.router, prefix=f"{API_PREFIX}/loops", tags=["loops"])
app.include_router(transposable.router, prefix=f"{API_PREFIX}/transposable", tags=["transposable"])

@app.get("/api/v1")
def api_root():
    return {"status": "ok", "service": "chromAPI", "version": "1.0.0"}
