"""
chromAPI: A FastAPI application for querying cis contacts across hicVerse samples. Built with FastAPI and Parquet databases.
"""
from fastapi import FastAPI

from routers import (
    metadata,
    files,
    exports,
    compartments,
    promoters,
    regions,
    loops,
)

app = FastAPI(
    title="chromAPI",
    description="API for querying cis contacts across hicVerse samples.",
    version="1.0.0",
    docs_url="/api/docs",
    redoc_url="/api/redoc",
    openapi_url="/api/openapi.json",
    openapi_tags=[
        {"name": "metadata", "description": "Dataset metadata and filtering"},
        {"name": "files", "description": "Download Hi-C files (.mcool, .hic)"},
        {"name": "exports", "description": "Export custom chromosome contact maps"},
        {"name": "loops", "description": "Loop-level queries and annotation"},
        {"name": "promoters", "description": "Promoter contact queries"},
        {"name": "regions", "description": "Generic genomic region queries"},
        {"name": "compartments", "description": "A/B compartment analysis"},
    ],
)
API_PREFIX = "/api/v1"

app.include_router(metadata.router, prefix=f"{API_PREFIX}/metadata", tags=["metadata"])
app.include_router(files.router, prefix=f"{API_PREFIX}/files", tags=["files"])
## what tags are ?

# Compartments 
app.include_router(compartments.router, prefix=f"{API_PREFIX}/compartments", tags=["compartments"])

# HiC endpoints
app.include_router(exports.router, prefix=f"{API_PREFIX}/exports", tags=["exports"])
app.include_router(promoters.router, prefix=f"{API_PREFIX}/promoters", tags=["promoters"])
app.include_router(regions.router, prefix=f"{API_PREFIX}/regions", tags=["regions"])
app.include_router(loops.router, prefix=f"{API_PREFIX}/loops", tags=["loops"])

@app.get("/api/v1")
def api_root():
    return {"status": "ok", "service": "chromAPI", "version": "1.0.0"}
