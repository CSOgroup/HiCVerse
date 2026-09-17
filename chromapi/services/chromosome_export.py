import os
import uuid
import gc
from pathlib import Path
from typing import List

import polars as pl
import pyarrow.parquet as pq

from state import state
from models.chrom import ChromosomeExportRequest
from constants.hic import VALUE_COLUMN_DTYPES

from services.common import (
    band_expressions,
    ensure_state_loaded,
    grouped_parquet_path,
    join_uri,
    validate_query_chrom,
)
from config import (
    PQ_DB,
    JOBS_DIR,
    CHR_EXPORT_LIMITS,
    EXPORT_ROW_GROUP_SIZE,
    EXPORT_COMPRESSION,
    BASE_COLUMNS,
    PARQUET_GROUP_SIZE,
    USE_S3,
    POLARS_S3_OPTIONS,
)

def get_chrom_parquet_files(resolution: str, chrom: str, chromapi_ids: List[int]) -> List[str]:
    """Group-shard files that hold the requested samples for this chromosome.

    Builds explicit paths (no glob / .exists) so it works on S3 as well as local —
    the same pattern used by the region / promoter / pixel query services. Only the
    shards containing the requested ChromAPI_IDs are read.
    """
    # `req.chrom` is a bare str on the request model and reaches this without a bin-table
    # lookup first, unlike the region/promoter paths. Read impact is nil today (only files
    # literally named group_NNN.parquet with the contact schema are opened), but the export
    # also builds an output filename from `chrom` — one refactor away from a write primitive.
    chrom = validate_query_chrom(chrom)
    group_size = PARQUET_GROUP_SIZE[resolution]
    base = join_uri(PQ_DB, resolution)   # layout is {PQ_DB}/{resolution}/{chrom}/group_NNN.parquet
    return sorted({
        grouped_parquet_path(base, chrom, cid, group_size)
        for cid in chromapi_ids
    })

def chromosome_export_to_parquet(req: ChromosomeExportRequest) -> dict:
    ensure_state_loaded()

    resolution = req.resolution
    chrom = req.chrom

    max_samples = CHR_EXPORT_LIMITS.get(resolution)

    if max_samples is None:
        raise ValueError(f"Unsupported resolution: {resolution}")

    atlas_ids = sorted(set(req.atlas_ids))

    if len(atlas_ids) > max_samples:
        raise ValueError(
            f"Too many samples for {resolution}. "
            f"Requested {len(atlas_ids)}, max allowed {max_samples}."
        )

    metadata = (
        state.M_main
        .select(["AtlasID", "ChromAPI_ID"])
        .with_columns([
            pl.col("AtlasID").cast(pl.Utf8),
            pl.col("ChromAPI_ID").cast(pl.Int32),
        ])
        .unique()
    )

    found = metadata.filter(pl.col("AtlasID").is_in(atlas_ids))
    found_atlas = found["AtlasID"].to_list()
    missing = sorted(set(atlas_ids) - set(found_atlas))

    if missing:
        raise ValueError(f"Unknown AtlasID values: {missing}")

    chromapi_ids = found["ChromAPI_ID"].to_list()

    value_cols = list(req.values)
    # Scan only what the shard has; band_id / band_bucket are derived below.
    columns = BASE_COLUMNS + value_cols

    files = get_chrom_parquet_files(resolution, chrom, chromapi_ids)

    if req.resolve_loci:
        bins = state.BIN_TABLES.get(resolution)

        if bins is None:
            raise ValueError(f"Missing bin table for resolution: {resolution}")

        bins = bins.with_columns([
            pl.col("BinID").cast(pl.Int32),
            pl.col("chrom").cast(pl.Utf8),
            pl.col("start").cast(pl.Int64),
            pl.col("end").cast(pl.Int64),
        ])

        bins1 = bins.rename({
            "BinID": "BinID1",
            "chrom": "chrom1",
            "start": "start1",
            "end": "end1",
        })

        bins2 = bins.rename({
            "BinID": "BinID2",
            "chrom": "chrom2",
            "start": "start2",
            "end": "end2",
        })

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
                pl.scan_parquet(file_path,
                                storage_options=POLARS_S3_OPTIONS
                                if USE_S3 else None
                                )
                .select(columns)
                .filter(pl.col("ChromAPI_ID").is_in(chromapi_ids))
                .with_columns(band_expressions())
                .collect(engine="streaming")
            )

            if df.is_empty():
                continue

            df = df.join(metadata, on="ChromAPI_ID", how="left")

            if req.resolve_loci:
                df = (
                    df
                    .join(bins1, on="BinID1", how="left")
                    .join(bins2, on="BinID2", how="left")
                )

            cast_exprs = [
                pl.col("AtlasID").cast(pl.Utf8),
                pl.col("ChromAPI_ID").cast(pl.Int32),
                pl.col("BinID1").cast(pl.Int32),
                pl.col("BinID2").cast(pl.Int32),
                pl.col("dist").cast(pl.Int32),
                pl.col("band_id").cast(pl.Int32),
                pl.col("band_bucket").cast(pl.Int32),
            ]

            if req.resolve_loci:
                cast_exprs.extend([
                    pl.col("chrom1").cast(pl.Utf8),
                    pl.col("start1").cast(pl.Int64),
                    pl.col("end1").cast(pl.Int64),
                    pl.col("chrom2").cast(pl.Utf8),
                    pl.col("start2").cast(pl.Int64),
                    pl.col("end2").cast(pl.Int64),
                ])
                
            cast_exprs.extend(
                [
                    pl.col(col).cast(dtype)
                    for col, dtype in VALUE_COLUMN_DTYPES.items()
                    if col in df.columns
                ]
            )

            df = df.with_columns(cast_exprs)

            # AtlasID only: ChromAPI_ID is how the backend addresses a shard, it is
            # derived from lookup_tables/AtlasID_to_chromAPI.json, and it is reassigned
            # whenever the database is rebuilt — so a downloaded export carrying it hands
            # the reader a number that will silently mean a different sample next
            # release. It is still scanned and filtered on (BASE_COLUMNS); it just does
            # not leave the process.
            ordered_cols = ["AtlasID"]

            if req.resolve_loci:
                ordered_cols.extend([
                    "chrom1", "start1", "end1",
                    "chrom2", "start2", "end2",
                ])

            ordered_cols.extend([
                "BinID1",
                "BinID2",
                "dist",
                "band_id",
                "band_bucket",
            ])

            ordered_cols.extend(value_cols)

            df = df.select([c for c in ordered_cols if c in df.columns])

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

        raise ValueError("Export produced zero rows.")

    return {
        "export_id": export_id,
        "file_name": file_name,
        "path": str(out_path),
        "n_rows": total_rows,
        "n_samples": len(atlas_ids),
        # Echoed so the file is self-describing: someone holding a parquet of BinIDs and
        # no coordinates can tell from the job record that it was asked for, and which
        # bin table resolves it.
        "resolve_loci": req.resolve_loci,
        "resolution": str(req.resolution),
    }
