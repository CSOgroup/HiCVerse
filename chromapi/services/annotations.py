"""Reference annotations (genes, cytobands) for the genome browser.

Replaces the browser's runtime calls to api.genome.ucsc.edu. The assets ship with
the code (config.ASSETS_DIR) and are built by
scripts/utils/fetch_reference_annotations.sh.

Field names deliberately match what UCSC's REST API returned for each track, which
is also each renderer's primary path — genes use txStart/txEnd (the renderer reads
`gene.txStart ?? gene.chromStart`), cytobands use chromStart/chromEnd. They differ
per track, and matching both exactly is what made swapping the data source a
two-URL change on the client instead of a rewrite of the drawing code.

The frames are parsed once on first use and held for the process lifetime: ~93k
gene rows is a few MB in memory, and re-reading the gzip per request would put a
decompress on the critical path of every pan.
"""
from __future__ import annotations

import polars as pl

from config import ASSETS_DIR, REF_GENOME

_GENES: pl.DataFrame | None = None
_CYTOBANDS: pl.DataFrame | None = None


def _load(name: str) -> pl.DataFrame:
    path = ASSETS_DIR / REF_GENOME / f"{name}.tsv.gz"
    if not path.exists():
        raise FileNotFoundError(
            f"Reference annotation missing: {path}. "
            "Build it with scripts/utils/fetch_reference_annotations.sh."
        )
    return pl.read_csv(path, separator="\t")


def genes_df() -> pl.DataFrame:
    global _GENES
    if _GENES is None:
        _GENES = _load("ncbiRefSeqCurated")
    return _GENES


def cytobands_df() -> pl.DataFrame:
    global _CYTOBANDS
    if _CYTOBANDS is None:
        _CYTOBANDS = _load("cytoBandIdeo")
    return _CYTOBANDS


def query_genes(chrom: str, start: int, end: int) -> list[dict]:
    """Genes overlapping [start, end) on `chrom`, sorted by position.

    Overlap, not containment: a gene straddling the edge of the view must still be
    drawn, partially, or long genes vanish when you zoom into their middle.

    Unlike the UCSC REST API there is no result cap here, so the caller gets every
    gene in the window — which is what let the client drop its partial-coverage
    bookkeeping.
    """
    df = genes_df()
    return (
        df.filter(
            (pl.col("chrom") == chrom)
            & (pl.col("txStart") < end)
            & (pl.col("txEnd") > start)
        )
        .sort("txStart")
        .to_dicts()
    )


def query_cytobands(chrom: str) -> list[dict]:
    """Every cytoband on `chrom`, sorted — the ideogram always draws the whole chromosome."""
    return (
        cytobands_df()
        .filter(pl.col("chrom") == chrom)
        .sort("chromStart")
        .to_dicts()
    )
