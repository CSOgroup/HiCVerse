from pathlib import Path
import polars as pl
from fastapi import HTTPException

def read_and_validate_bedpe(
    path: str | Path,
    chrom: str,
    max_loops: int = 1000,
) -> pl.DataFrame:
    df = pl.read_csv(path, separator="\t", infer_schema_length=1000)

    required = {"chrom1", "start1", "end1", "chrom2", "start2", "end2"}
    missing = required - set(df.columns)
    if missing:
        raise HTTPException(
            status_code=400,
            detail=f"Missing required BEDPE columns: {', '.join(sorted(missing))}",
        )

    if "loopID" not in df.columns:
        df = df.with_row_index("loopID")

    df = df.select([
        pl.col("loopID"),
        pl.col("chrom1").cast(pl.Utf8),
        pl.col("start1").cast(pl.Int64),
        pl.col("end1").cast(pl.Int64),
        pl.col("chrom2").cast(pl.Utf8),
        pl.col("start2").cast(pl.Int64),
        pl.col("end2").cast(pl.Int64),
    ])

    df = df.filter(
        (pl.col("chrom1") == chrom) &
        (pl.col("chrom2") == chrom)
    )

    if df.is_empty():
        raise HTTPException(
            status_code=400,
            detail=f"No loops found for {chrom}",
        )

    if df.height > max_loops:
        raise HTTPException(
            status_code=400,
            detail=f"Too many loops: {df.height}. Max allowed is {max_loops}",
        )

    bad = df.filter(
        (pl.col("start1") >= pl.col("end1")) |
        (pl.col("start2") >= pl.col("end2"))
    )
    if not bad.is_empty():
        raise HTTPException(
            status_code=400,
            detail="Some loops have invalid coordinates",
        )

    return df
