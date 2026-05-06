import os
import uuid
import gc
from pathlib import Path
from typing import List

import polars as pl
import pyarrow.parquet as pq
from fastapi import HTTPException

from models.chrom import ChromosomeExportRequest
from config import (
    CIS_NEW,
    BIN_TABLES_PATHS,
    JOBS_DIR,
    METADATA_FILE,
    CHR_EXPORT_LIMITS,
    EXPORT_ROW_GROUP_SIZE,
    EXPORT_COMPRESSION,
    BASE_COLUMNS,
)
METADATA_FILE = Path(METADATA_FILE)
CIS_NEW = Path(CIS_NEW)
JOBS_DIR = Path(JOBS_DIR)
BIN_TABLES_PATH = Path(BIN_TABLES_PATHS["10kbp"]).parent

def get_chrom_parquet_files(resolution: str, chrom: str) -> List[Path]:
    chrom_dir = CIS_NEW / resolution / chrom

    if not chrom_dir.exists():
        raise HTTPException(
            status_code=404,
            detail=f"No chromosome directory found: {chrom_dir}",
        )

    files = sorted(chrom_dir.glob("*.parquet"))

    if not files:
        raise HTTPException(
            status_code=404,
            detail=f"No parquet files found for {resolution}/{chrom}",
        )

    return files


def load_bin_table(resolution: str) -> pl.DataFrame:
    path = BIN_TABLES_PATH / f"bins_{resolution}.tsv"

    if not path.exists():
        raise HTTPException(
            status_code=404,
            detail=f"Missing bin table: {path}",
        )

    return (
        pl.read_csv(
            path,
            separator="\t",
            has_header=False,
            new_columns=["BinID", "chrom", "start", "end"],
        ).with_columns(
            [
                pl.col("BinID").cast(pl.Int32),
                pl.col("chrom").cast(pl.Utf8),
                pl.col("start").cast(pl.Int64),
                pl.col("end").cast(pl.Int64),
            ]
        )
    )

def load_metadata_map() -> pl.DataFrame:
    if not METADATA_FILE.exists():
        raise HTTPException(
            status_code=404,
            detail=f"Missing metadata file: {METADATA_FILE}",
        )

    return (
        pl.read_csv(METADATA_FILE)
        .select(["AtlasID", "ChromAPI_ID"])
        .with_columns(
            [
                pl.col("AtlasID").cast(pl.Utf8),
                pl.col("ChromAPI_ID").cast(pl.Int32),
            ]
        )
        .unique()
    )


def resolve_atlas_ids_to_chromapi_ids(
    atlas_ids: List[str],
    metadata: pl.DataFrame,
) -> List[int]:
    requested = sorted(set(atlas_ids))

    found = metadata.filter(pl.col("AtlasID").is_in(requested))

    found_atlas = found["AtlasID"].to_list()
    missing = sorted(set(requested) - set(found_atlas))

    if missing:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown AtlasID values: {missing}",
        )

    return found["ChromAPI_ID"].to_list()


def add_loci(df: pl.DataFrame, bins: pl.DataFrame) -> pl.DataFrame:
    bins1 = bins.rename(
        {
            "BinID": "BinID1",
            "chrom": "chrom1",
            "start": "start1",
            "end": "end1",
        }
    )

    bins2 = bins.rename(
        {
            "BinID": "BinID2",
            "chrom": "chrom2",
            "start": "start2",
            "end": "end2",
        }
    )

    return (
        df
        .join(bins1, on="BinID1", how="left")
        .join(bins2, on="BinID2", how="left")
    )


def add_atlas_id(df: pl.DataFrame, metadata: pl.DataFrame) -> pl.DataFrame:
    return df.join(metadata, on="ChromAPI_ID", how="left")


def enforce_export_schema(df: pl.DataFrame) -> pl.DataFrame:
    exprs = [
        pl.col("AtlasID").cast(pl.Utf8),
        pl.col("ChromAPI_ID").cast(pl.Int32),
        pl.col("BinID1").cast(pl.Int32),
        pl.col("BinID2").cast(pl.Int32),
        pl.col("dist").cast(pl.Int32),
        pl.col("band_id").cast(pl.Int32),
        pl.col("band_bucket").cast(pl.Int32),
    ]

    if "chrom1" in df.columns:
        exprs.extend(
            [
                pl.col("chrom1").cast(pl.Utf8),
                pl.col("start1").cast(pl.Int64),
                pl.col("end1").cast(pl.Int64),
                pl.col("chrom2").cast(pl.Utf8),
                pl.col("start2").cast(pl.Int64),
                pl.col("end2").cast(pl.Int64),
            ]
        )

    if "RawCount" in df.columns:
        exprs.append(pl.col("RawCount").cast(pl.Int32))

    if "BalancedCount" in df.columns:
        exprs.append(pl.col("BalancedCount").cast(pl.Float32))

    if "KR_OE" in df.columns:
        exprs.append(pl.col("KR_OE").cast(pl.Float32))

    return df.with_columns(exprs)


def order_export_columns(
    df: pl.DataFrame,
    value_cols: List[str],
    resolve_loci: bool,
) -> pl.DataFrame:
    cols = ["AtlasID", "ChromAPI_ID"]

    if resolve_loci:
        cols.extend(
            [
                "chrom1",
                "start1",
                "end1",
                "chrom2",
                "start2",
                "end2",
            ]
        )

    cols.extend(
        [
            "BinID1",
            "BinID2",
            "dist",
            "band_id",
            "band_bucket",
        ]
    )

    cols.extend(value_cols)

    cols = [c for c in cols if c in df.columns]

    return df.select(cols)


def chromosome_export_to_parquet(req: ChromosomeExportRequest) -> dict:
    resolution = req.resolution.value
    chrom = req.chrom

    max_samples = CHR_EXPORT_LIMITS.get(resolution)

    if max_samples is None:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported resolution: {resolution}",
        )

    atlas_ids = sorted(set(req.atlas_ids))

    if len(atlas_ids) > max_samples:
        raise HTTPException(
            status_code=413,
            detail=(
                f"Too many samples for {resolution}. "
                f"Requested {len(atlas_ids)}, max allowed {max_samples}."
            ),
        )

    metadata = load_metadata_map()

    chromapi_ids = resolve_atlas_ids_to_chromapi_ids(
        atlas_ids=atlas_ids,
        metadata=metadata,
    )

    value_cols = [v.value for v in req.values]
    columns = BASE_COLUMNS + value_cols

    files = get_chrom_parquet_files(resolution, chrom)
    bins = load_bin_table(resolution) if req.resolve_loci else None

    JOBS_DIR.mkdir(parents=True, exist_ok=True)

    export_id = uuid.uuid4().hex[:12]
    file_name = f"hicverse_{resolution}_{chrom}_{export_id}.parquet"
    out_path = JOBS_DIR / file_name

    writer = None
    schema = None
    total_rows = 0

    try:
        for file_path in files:
            df = (
                pl.scan_parquet(file_path)
                .select(columns)
                .filter(pl.col("ChromAPI_ID").is_in(chromapi_ids))
                .collect(engine="streaming")
                )
            if df.is_empty():
                continue

            df = add_atlas_id(df, metadata)

            if req.resolve_loci:
                df = add_loci(df, bins)

            df = enforce_export_schema(df)
            df = order_export_columns(
                df=df,
                value_cols=value_cols,
                resolve_loci=req.resolve_loci,
            )

            table = df.to_arrow()

            if writer is None:
                writer = pq.ParquetWriter(
                    where=out_path,
                    schema=table.schema,
                    compression=EXPORT_COMPRESSION,
                )
                schema = table.schema

            elif table.schema != schema:
                table = table.cast(schema)

            writer.write_table(
                table,
                row_group_size=EXPORT_ROW_GROUP_SIZE[resolution],
            )

            total_rows += df.height

            del df
            del table
            gc.collect()

    finally:
        if writer is not None:
            writer.close()

    if total_rows == 0:
        if out_path.exists():
            os.remove(out_path)

        raise HTTPException(
            status_code=404,
            detail="Export produced zero rows.",
        )

    return {
        "export_id": export_id,
        "file_name": file_name,
        "path": str(out_path),
        "n_rows": total_rows,
        "n_samples": len(atlas_ids),
    }
