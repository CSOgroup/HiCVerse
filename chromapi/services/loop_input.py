from pathlib import Path
import polars as pl
from fastapi import HTTPException

_ANCHOR_COLS = ["chrom1", "start1", "end1", "chrom2", "start2", "end2"]


def _looks_headerless(path: Path) -> bool:
    """True if the first data line is coordinates rather than column names.

    A BEDPE file has no header by definition, so the first line is `chrom1  start1 ...`
    with integers in columns 2 and 3. Only a header line has words there. Lines starting
    with `#` (browser/track comments) are skipped before looking.
    """
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if line.startswith("#") or not line.strip():
                continue
            f = line.rstrip("\n").split("\t")
            return len(f) >= 6 and f[1].strip().isdigit() and f[2].strip().isdigit()
    return False


def _read(path: Path) -> pl.DataFrame:
    """Read a loop list with or without a header row.

    Headerless (standard BEDPE): the first six columns are the two anchors and column
    seven, the BEDPE `name` field, becomes loopID when present. Headed (the TSV the UI
    documents): columns are taken by name and loopID is optional. Either way the caller
    gets the same seven columns back.
    """
    if _looks_headerless(path):
        df = pl.read_csv(path, separator="\t", has_header=False,
                         infer_schema_length=1000, comment_prefix="#")
        if df.width < 6:
            raise HTTPException(400, "A BEDPE line needs at least six tab-separated columns")
        rename = {df.columns[i]: _ANCHOR_COLS[i] for i in range(6)}
        if df.width >= 7:
            rename[df.columns[6]] = "loopID"
        return df.rename(rename)
    return pl.read_csv(path, separator="\t", infer_schema_length=1000, comment_prefix="#")


def read_and_validate_bedpe(
    path: str | Path,
    chrom: str,
    max_loops: int = 1000,
) -> pl.DataFrame:
    df = _read(Path(path))

    missing = set(_ANCHOR_COLS) - set(df.columns)
    if missing:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Missing required BEDPE columns: {', '.join(sorted(missing))}. "
                "Either a headerless BEDPE (chrom1 start1 end1 chrom2 start2 end2 [name]) "
                "or a TSV with those column names."
            ),
        )

    if "loopID" not in df.columns:
        df = df.with_row_index("loopID")

    df = df.select([
        # Utf8 whichever way it arrived (row index, BEDPE name, or a numeric id column):
        # it travels through to the export unchanged, and a mixed dtype across jobs is
        # a nuisance for anyone concatenating them.
        pl.col("loopID").cast(pl.Utf8),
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
