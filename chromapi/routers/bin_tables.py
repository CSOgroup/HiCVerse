"""
Endpoints for downloading or streaming bin tables.

Resources:
- bin table
- annotation table: bin table + annotation
"""

from pathlib import Path

import polars as pl
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.concurrency import run_in_threadpool

from config import PQ_DB, META_DIR, SUPPORTED_RESOLUTIONS
from models.common import TableFormat

BIN_TABLES_ROOT = Path(PQ_DB) / "bin_tables"
ANN_BINS_ROOT   = META_DIR / "bin_tables"

# Curated numeric columns available for the genome browser annotation bar.
# Keys are the column names in the parquet; values are display labels.
ANN_TRACK_COLUMNS: dict[str, str] = {
    "met_score":               "Methylation score",
    "Gene-Density":            "Gene density",
    "Promoter-Density":        "Promoter density",
    "HouseKeep-Density":       "Housekeeping genes",
    "Exons-Density":           "Exon density",
    "Consensus_ATAC-Density":  "ATAC-seq (consensus)",
    "AbcProm-Density":         "ABC promoters",
    "AbcShort-Density":        "ABC short",
    "AbcMid-Density":          "ABC mid",
    "AbcLong-Density":         "ABC long",
    "AbcExtremeLong-Density":  "ABC extreme-long",
    "lncRNA-Density":          "lncRNA density",
    "miRNA-Density":           "miRNA density",
    "LINE-Density":            "LINE repeats",
    "SINE-Density":            "SINE repeats",
    "LTR-Density":             "LTR retrotransposons",
    "DNA-Density":             "DNA transposons",
    "LINE_L1-Density":         "L1 elements",
    "SINE_Alu-Density":        "Alu elements",
}

# Map density column → companion IDs column (if present in parquet)
IDS_COL_MAP: dict[str, str] = {
    "Gene-Density":            "Gene-IDs-list",
    "HouseKeep-Density":       "HouseKeep-IDs-list",
    "miRNA-Density":           "miRNA-IDs",
    "snRNA-Density":           "snRNA-IDs",
    "lncRNA-Density":          "lncRNA-IDs",
    "LINE-Density":            "LINE-IDs",
    "SINE-Density":            "SINE-IDs",
    "LTR-Density":             "LTR-IDs",
    "DNA-Density":             "DNA-IDs",
    "LINE_L1-Density":         "LINE_L1-IDs",
    "SINE_Alu-Density":        "SINE_Alu-IDs",
    "AbcProm-Density":         "AbcProm-IDs",
    "AbcShort-Density":        "AbcShort-IDs",
    "AbcMid-Density":          "AbcMid-IDs",
    "AbcLong-Density":         "AbcLong-IDs",
    "AbcExtremeLong-Density":  "AbcExtremeLong-IDs",
}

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


@router.get(
    "/annotations/{res}/columns",
    summary="List available annotation track columns",
    description="Returns the curated list of numeric columns available for the genome browser annotation bar.",
)
async def list_annotation_columns(res: str):
    _validate_resolution(res)
    path = ANN_BINS_ROOT / f"ann_bins_{res}.parquet"
    if not path.is_file():
        raise HTTPException(404, f"Annotation table not found for resolution {res}")
    return [{"column": col, "label": label} for col, label in ANN_TRACK_COLUMNS.items()]


@router.get(
    "/annotations/{res}/region",
    summary="Fetch annotation track values for a genomic region",
    description=(
        "Returns per-bin annotation values for a specific region. "
        "Use the `column` param to select which track (e.g. GC_Content, Gene-Density). "
        "Returns [{start, end, value}] with nulls dropped."
    ),
)
async def fetch_annotation_region(
    res:    str,
    chrom:  str,
    start:  int,
    end:    int,
    column: str = Query(..., description="Annotation column name (see /columns endpoint)"),
):
    _validate_resolution(res)

    if column not in ANN_TRACK_COLUMNS:
        raise HTTPException(
            400,
            f"Unknown column '{column}'. Available: {', '.join(ANN_TRACK_COLUMNS)}",
        )

    path = ANN_BINS_ROOT / f"ann_bins_{res}.parquet"
    if not path.is_file():
        raise HTTPException(404, f"Annotation table not found for resolution {res}")

    ids_col = IDS_COL_MAP.get(column)

    def _query():
        # Determine which IDs column to fetch (if any) and whether it exists in parquet
        schema = pl.read_parquet_schema(str(path))
        select_cols = ["start", "end", column]
        has_ids = ids_col is not None and ids_col in schema
        if has_ids:
            select_cols.append(ids_col)

        df = (
            pl.scan_parquet(str(path))
            .filter(
                (pl.col("chrom") == chrom) &
                (pl.col("start") <  end) &
                (pl.col("end")   >  start)
            )
            .select(select_cols)
            .rename({column: "value"})
            .drop_nulls("value")
            .collect()
        )

        rows = []
        for r in df.to_dicts():
            raw_ids = r.get(ids_col, "") if has_ids else ""
            ids = [i.strip() for i in (raw_ids or "").split(",") if i.strip()]
            rows.append({"start": r["start"], "end": r["end"], "value": r["value"], "ids": ids})
        return rows

    return await run_in_threadpool(_query)


@router.get(
    "/annotations/{res}/promoters",
    summary="Fetch promoter IDs per bin for a genomic region",
    description=(
        "Returns bins that contain promoters, with the list of promoter IDs "
        "(from Promoter-IDs-list column, comma-separated string). "
        "Returns [{start, end, count, ids}] with empty bins dropped."
    ),
)
async def fetch_promoter_bins(
    res:   str,
    chrom: str,
    start: int,
    end:   int,
):
    _validate_resolution(res)
    path = ANN_BINS_ROOT / f"ann_bins_{res}.parquet"
    if not path.is_file():
        raise HTTPException(404, f"Annotation table not found for resolution {res}")

    def _query():
        return (
            pl.scan_parquet(str(path))
            .filter(
                (pl.col("chrom") == chrom) &
                (pl.col("start") <  end) &
                (pl.col("end")   >  start)
            )
            .select(["start", "end", "Promoter-Count", "Promoter-IDs-list"])
            .drop_nulls("Promoter-IDs-list")
            .filter(pl.col("Promoter-Count") > 0)
            .collect()
        )

    df = await run_in_threadpool(_query)
    rows = []
    for r in df.to_dicts():
        ids = [i.strip() for i in (r["Promoter-IDs-list"] or "").split(",") if i.strip()]
        if ids:
            rows.append({"start": r["start"], "end": r["end"],
                         "count": r["Promoter-Count"], "ids": ids})
    return rows
