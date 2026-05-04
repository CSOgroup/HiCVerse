from fastapi import FastAPI
from routers import (
    metadata_endpoints,
    compartments,
    promoter_endpoints,
    region_endpoints,
    loop_ann_endpoints
)    

app = FastAPI(
    title="Hi-C Atlas API",
    docs_url="/api/docs",
    redoc_url="/api/redoc",
    openapi_url="/api/openapi.json",
)

app.include_router(metadata_endpoints.router, prefix="/api")
app.include_router(compartments.router, prefix="/api")
app.include_router(promoter_endpoints.router, prefix="/api")
app.include_router(region_endpoints.router, prefix="/api/v1/contacts")
app.include_router(loop_ann_endpoints.router, prefix="/api/v1/loops")

@app.get("/api")
def api_root():
    return {"status": "ok", "service": "chromapi"}
