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


def locate_gene(name: str) -> dict | None:
    """Resolve a gene symbol to a single locus and its transcription start site.

    The annotation holds one row per transcript, so a symbol usually matches several,
    and they disagree about where the gene begins. The span returned is the union of
    every transcript on the chosen chromosome — the outermost start and end — which is
    what a viewing window should be built around.

    The TSS is strand-aware: txStart for + strand genes, txEnd for -, because "500 kb
    upstream of the promoter" means opposite genomic directions for the two. Getting
    this backwards is silent — you get a window of the right size in the wrong place,
    and nothing about the result says so.

    A symbol occurring on more than one chromosome (a handful do, via patches or
    pseudoautosomal regions) resolves to whichever carries the most transcripts, and the
    others are reported in `other_chroms` so the caller can say the choice was made.
    """
    df = genes_df().filter(pl.col("name2") == name)
    if df.height == 0:
        return None

    counts = df.group_by("chrom").len().sort("len", descending=True)
    chrom = counts["chrom"][0]
    others = [c for c in counts["chrom"].to_list() if c != chrom]

    g = df.filter(pl.col("chrom") == chrom)
    start = int(g["txStart"].min())
    end = int(g["txEnd"].max())
    strand = g["strand"].mode()[0] if "strand" in g.columns else "+"
    tss = start if strand == "+" else end

    return {
        "name": name,
        "chrom": chrom,
        "start": start,
        "end": end,
        "strand": strand,
        "tss": tss,
        "n_transcripts": g.height,
        "other_chroms": others,
    }


def query_cytobands(chrom: str) -> list[dict]:
    """Every cytoband on `chrom`, sorted — the ideogram always draws the whole chromosome."""
    return (
        cytobands_df()
        .filter(pl.col("chrom") == chrom)
        .sort("chromStart")
        .to_dicts()
    )
