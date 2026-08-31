"""Reference annotation endpoints — genes and cytobands for the genome browser.

Self-hosted replacement for the browser's runtime calls to api.genome.ucsc.edu,
which were a third-party dependency on a page's critical path and were not in the
production CSP allowlist.
"""
from fastapi import APIRouter, HTTPException, Query

from core.cache import cached_json, make_key
from core.limits import light_semaphore, run_guarded
from services import annotations as ann

router = APIRouter(tags=["annotations"])

# Static reference data: it only changes when the shipped asset is rebuilt, which
# means a new image. Cache keys are namespaced by DATA_VERSION anyway.
ANNOTATION_TTL = 24 * 60 * 60


@router.get(
    "/genes",
    summary="RefSeq genes overlapping a region",
    description=(
        "NCBI RefSeq Curated transcripts overlapping the requested region, as "
        "chrom/chromStart/chromEnd/name/name2/strand. Every overlapping gene is "
        "returned — there is no result cap."
    ),
)
async def get_genes(
    chrom: str = Query(..., examples=["chr17"]),
    start: int = Query(..., ge=0),
    end: int = Query(..., gt=0),
):
    if start >= end:
        raise HTTPException(400, "start must be less than end")

    async def _compute():
        # Guard inside the compute path so a cache hit never takes a query slot.
        return await run_guarded(light_semaphore, ann.query_genes, chrom, start, end)

    key = make_key("annotations_genes", {"chrom": chrom, "start": start, "end": end})
    return await cached_json(key, _compute, ttl=ANNOTATION_TTL)


@router.get(
    "/gene",
    summary="Locate a gene symbol, with a ready-made viewing window",
    description=(
        "Resolves a gene symbol to its chromosome, span and transcription start site, "
        "and returns a window of `flank` bp either side of the TSS ready to drop into a "
        "region query.\n\n"
        "The window is centred on the TSS rather than the gene body, and the TSS is "
        "strand-aware: for a minus-strand gene it is txEnd, not txStart. The span is the "
        "union of every transcript for the symbol, since the annotation holds one row per "
        "transcript and they disagree about where the gene starts."
    ),
)
async def locate_gene(
    name: str = Query(..., min_length=1, max_length=64, examples=["HOXA1"]),
    flank: int = Query(
        500_000, ge=1_000, le=5_000_000,
        description="Base pairs either side of the TSS. The default gives a 1 Mb window.",
    ),
):
    async def _compute():
        hit = await run_guarded(light_semaphore, ann.locate_gene, name)
        if hit is None:
            raise HTTPException(404, f"Unknown gene symbol: {name}")
        # Clamped at zero: a TSS inside the first `flank` bases of a chromosome would
        # otherwise produce a negative start, which downstream region queries reject with
        # a validation error that says nothing about the real cause.
        return {
            **hit,
            "window_start": max(0, hit["tss"] - flank),
            "window_end": hit["tss"] + flank,
            "flank": flank,
        }

    key = make_key("annotations_gene", {"name": name, "flank": flank})
    return await cached_json(key, _compute, ttl=ANNOTATION_TTL)


@router.get(
    "/cytobands",
    summary="Cytogenetic bands for a chromosome",
    description="All cytoband intervals on the chromosome, for the ideogram.",
)
async def get_cytobands(chrom: str = Query(..., examples=["chr1"])):
    async def _compute():
        return await run_guarded(light_semaphore, ann.query_cytobands, chrom)

    return await cached_json(
        make_key("annotations_cytobands", {"chrom": chrom}),
        _compute,
        ttl=ANNOTATION_TTL,
    )
