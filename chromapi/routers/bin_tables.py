"""
Endpoints for downloading or streaming bin tables.

Resources:
- bin table
- annotation table: bin table + annotation
"""

from pathlib import Path

import polars as pl
from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, StreamingResponse

from config import PQ_DB, SUPPORTED_RESOLUTIONS
from models.common import TableFormat

BIN_TABLES_ROOT = Path(PQ_DB) / "bin_tables"

router = APIRouter(tags=["bins"])

def _validate_resolution(res: str) -> None:
    if res not in SUPPORTED_RESOLUTIONS:
        raise HTTPException(400, f"Unsupported resolution: {res}")


def _resolve_table_path(
    prefix: str,
    res: str,
    ftype: TableFormat,
) -> Path:
    suffix = {
        TableFormat.parquet: "parquet",
        TableFormat.tsv: "tsv",
        TableFormat.gzip: "tsv.gz",
    }.get(ftype)

    if suffix is None:
        raise HTTPException(400, f"Unsupported file format: {ftype}")

    return BIN_TABLES_ROOT / f"{prefix}_{res}.{suffix}"


def _stream_ndjson_from_parquet(path: Path):
    df = pl.read_parquet(path)

    for row in df.iter_rows(named=True):
        yield pl.DataFrame([row]).write_ndjson()


def _return_table(
    path: Path,
    ftype: TableFormat,
    filename: str,
):
    if not path.is_file():
        raise HTTPException(404, f"File not found: {path.name}")

    if ftype == TableFormat.ndjson:
        return StreamingResponse(
            _stream_ndjson_from_parquet(path),
            media_type="application/x-ndjson",
            headers={
                "Content-Disposition": f'inline; filename="{filename}.ndjson"',
            },
        )

    media_type = {
        TableFormat.parquet: "application/octet-stream",
        TableFormat.tsv: "text/tab-separated-values",
        TableFormat.gzip: "application/gzip",
    }.get(ftype, "application/octet-stream")

    return FileResponse(
        path,
        media_type=media_type,
        filename=path.name,
    )


@router.get(
    "/tables/{res}",
    summary="Download or stream bin table",
    description="Download a bin table as parquet/TSV, or stream it as NDJSON.",
)
async def fetch_bin_table(
    res: str,
    ftype: TableFormat = TableFormat.parquet,
):
    _validate_resolution(res)

    if ftype == TableFormat.gzip:
        raise HTTPException(400, "Bin tables support parquet, tsv, or ndjson")

    source_type = TableFormat.parquet if ftype == TableFormat.ndjson else ftype
    path = _resolve_table_path("bins", res, source_type)

    return _return_table(
        path=path,
        ftype=ftype,
        filename=f"bins_{res}",
    )


@router.get(
    "/annotations/{res}",
    summary="Download or stream annotation table",
    description="Download an annotation table as parquet/gzipped TSV, or stream it as NDJSON.",
)
async def fetch_annotations(
    res: str,
    ftype: TableFormat = TableFormat.parquet,
):
    _validate_resolution(res)

    if ftype == TableFormat.tsv:
        raise HTTPException(
            400,
            "Annotation tables support parquet, gzip, or ndjson",
        )

    source_type = TableFormat.parquet if ftype == TableFormat.ndjson else ftype
    path = _resolve_table_path("ann_bins", res, source_type)

    return _return_table(
        path=path,
        ftype=ftype,
        filename=f"ann_bins_{res}",
    )
# """
# Endpoints for downloading bin tables.
# Doc:
# - bin table
# - annotation table (bin table + annotation)
# """
# import os
# from pathlib import Path
# from fastapi import APIRouter, HTTPException
# from fastapi.responses import FileResponse

# from config import PQ_DB, RESOLUTIONS
# from models.common import Resolution, TableFormat

# ANNOTATIONS_ROOT = Path(PQ_DB) / "bin_tables" 

# router = APIRouter(tags=["bins"],
#                    summary="Endpoints for downloading annotations.",
#                    description="Endpoints for downloading annotations."
# )

# @router.get("/tables/{res}",
# async def fetch_bin_table(
#         res: str,
#         ftype: str):
#     if ftype not in ["parquet", "tsv"]:
#         raise HTTPException(400, f"Unsupported file format: {ftype}")

#     if res not in RESOLUTIONS:
#         raise HTTPException(400, f"Unsupported resolution: {res}")
#     ## det suffix
#     sfix = 'parquet' if ftype == 'parquet' else '.tsv'
#     fetchpath = ANNOTATIONS_ROOT / f"bins_{res}.{sfix}"

#     if not fetchpath.is_file():
#         raise HTTPException(404, f"Bin table file not found for resolution {res} and format {ftype}")

#     return FileResponse(
#         path,
#         media_type="application/octet-stream",
#         filename=fetchpath.name,
#     )
    
# @router.get("/annotations/{res}",
# async def fetch_annotations(
#         res: str,
#         ftype: str):
#     if ftype not in ["parquet", "gzip"]:
#         raise HTTPException(400, f"Unsupported file format: {ftype}")

#     if res not in RESOLUTIONS:
#         raise HTTPException(400, f"Unsupported resolution: {res}")
#     ## det suffix
#     sfix = 'parquet' if ftype == 'parquet' else '.tsv.gz'
#     fetchpath = ANNOTATIONS_ROOT / f"ann_bins_{res}.{sfix}"

#     if not fetchpath.is_file():
#         raise HTTPException(404, f"Annotation file not found for resolution {res} and format {ftype}")

#     return FileResponse(
#         path,
#         media_type="application/octet-stream",
#         filename=fetchpath.name,
#     )
