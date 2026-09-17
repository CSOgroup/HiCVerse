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

from config import META_DIR
from core.cache import cached_json, make_key
from core.limits import light_semaphore, run_guarded
from models.common import TableFormat, Resolution
from services.common import EXCLUDED_CHROMOSOMES, QUERY_CHROMOSOMES, validate_query_chrom

# These tables change only when a release is rebuilt, so they can be cached hard. Cache
# keys are namespaced with DATA_VERSION by make_key(), which is what invalidates them on
# a release. Matches METADATA_TTL in routers/metadata.py.
ANN_TTL = 24 * 60 * 60

# Both roots are META_DIR: these endpoints serve files off local disk (FileResponse /
# streamed reads), so the source has to be a real path. It used to be
# `Path(PQ_DB) / "bin_tables"`, which is correct only when USE_S3 is off — under S3
# PQ_DB is "s3://bucket/hot/db_parquet" and Path() mangles it to
# "s3:/bucket/hot/db_parquet/bin_tables", which never exists, so /bins/tables/{res}
# answered 404 for every request in production. META_DIR/bin_tables holds the same
# files (the copies under the contact DB are the build-side originals synced to S3).
BIN_TABLES_ROOT = META_DIR / "bin_tables"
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

# `res` is typed as the shared Resolution Literal on every endpoint below, so an
# unsupported resolution is a 422 (matching the rest of the API) before any handler runs.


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
    "/chromosomes",
    summary="The chromosomes the query database holds",
    description=(
        "Every chromosome a query endpoint accepts — contact regions, pixels, "
        "compartments, exports and bin annotations alike. Anything else is a 400 naming "
        "this list.\n\n"
        "`excluded` are chromosomes present in the source mcools (see the per-sample "
        "`hasChrY`/`hasChrM` metadata) but left out of every derived store: chrY is "
        "empty for the female half of the collection and chrM is a 16 kb circle no bin "
        "table represents. The HiGlass viewer still shows them; the query API does not."
    ),
)
async def list_chromosomes():
    return {"chromosomes": list(QUERY_CHROMOSOMES), "excluded": list(EXCLUDED_CHROMOSOMES)}


@router.get(
    "/tables/{res}",
    summary="Download or stream the canonical bin table",
    description=(
        "The bin definitions every BinID in this API indexes: `BinID, chrom, start, "
        "end`. Available as parquet (default), `tsv`, or streamed `ndjson`.\n\n"
        "**You should not need this to read a response.** Every endpoint that returns a "
        "BinID also returns its `chrom`/`start`/`end`. It is here for the reverse "
        "direction: constructing a BinID yourself, or joining a hicVerse export to your "
        "own binned data.\n\n"
        "**Do not reconstruct BinIDs arithmetically.** They are not "
        "`floor(position / resolution)` plus a chromosome offset, for two reasons:\n\n"
        "- chrY and chrM are absent from all three tables.\n"
        "- The final, partial bin of each chromosome is *kept* at 10kbp and 100kbp and "
        "*trimmed* at 50kbp. So the rule you infer at one resolution is wrong at "
        "another: at 50kbp a computed ID drifts by one bin per chromosome, reaching 22 "
        "bins (1.1 Mb) by chrX — and every drifted ID is still a valid ID, so nothing "
        "errors.\n\n"
        "Sizes: 303,114 bins at 10kbp, 60,607 at 50kbp, 30,321 at 100kbp (hg38)."
    ),
)
async def fetch_bin_table(
    res: Resolution,
    ftype: TableFormat = TableFormat.parquet,
):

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
    res: Resolution,
    ftype: TableFormat = TableFormat.parquet,
):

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
async def list_annotation_columns(res: Resolution):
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
        "Returns [{BinID, chrom, start, end, value, ids}] with nulls dropped."
    ),
)
async def fetch_annotation_region(
    res:    Resolution,
    chrom:  str,
    start:  int,
    end:    int,
    column: str = Query(..., description="Annotation column name (see /columns endpoint)"),
):
    validate_query_chrom(chrom)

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
        # BinID and chrom come along. The annotation table is keyed by BinID and the rows
        # were being served as bare {start, end, value}: no chromosome, so a row could not
        # say where it was without the request that produced it, and no BinID, from a
        # table that has one — which is the shape /bins/tables/{res} now warns callers
        # they cannot reconstruct.
        select_cols = ["BinID", "chrom", "start", "end", column]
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
            rows.append({
                "BinID": r["BinID"], "chrom": r["chrom"],
                "start": r["start"], "end": r["end"],
                "value": r["value"], "ids": ids,
            })
        return rows

    # The guard sits inside _compute so a cache hit never consumes a query slot — the
    # browser re-requests the same window constantly while panning, and those repeats
    # should cost nothing.
    async def _compute():
        return await run_guarded(light_semaphore, _query)

    return await cached_json(
        make_key("ann_region", {
            "res": str(res), "chrom": chrom, "start": start, "end": end, "column": column,
        }),
        _compute,
        ttl=ANN_TTL,
    )


@router.get(
    "/annotations/{res}/promoters",
    summary="Fetch promoter IDs per bin for a genomic region",
    description=(
        "Returns bins that contain promoters, with the list of promoter IDs "
        "(from Promoter-IDs-list column, comma-separated string). "
        "Returns [{BinID, chrom, start, end, count, ids}] with empty bins dropped."
    ),
)
async def fetch_promoter_bins(
    res:   Resolution,
    chrom: str,
    start: int,
    end:   int,
):
    validate_query_chrom(chrom)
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
            # BinID and chrom for the same reason as the region route above.
            .select(["BinID", "chrom", "start", "end",
                     "Promoter-Count", "Promoter-IDs-list"])
            .drop_nulls("Promoter-IDs-list")
            .filter(pl.col("Promoter-Count") > 0)
            .collect()
        )

    async def _compute():
        df = await run_guarded(light_semaphore, _query)
        rows = []
        for r in df.to_dicts():
            ids = [i.strip() for i in (r["Promoter-IDs-list"] or "").split(",") if i.strip()]
            if ids:
                rows.append({"BinID": r["BinID"], "chrom": r["chrom"],
                             "start": r["start"], "end": r["end"],
                             "count": r["Promoter-Count"], "ids": ids})
        return rows

    return await cached_json(
        make_key("ann_promoters", {
            "res": str(res), "chrom": chrom, "start": start, "end": end,
        }),
        _compute,
        ttl=ANN_TTL,
    )
