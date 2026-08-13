# models/pixels.py
from pydantic import BaseModel, Field

from config import MAX_PIXEL_QUERY_SIZE
from models.common import Resolution, PassthroughModel

class PixelAnchor(BaseModel):
    chrom: str = Field(..., examples=["chr1"])
    start: int = Field(..., ge=0, examples=[827232])
    end: int = Field(..., ge=0, examples=[827840])


class PixelNeighborhoodRequest(BaseModel):
    anchor: PixelAnchor
    # Bounded like every other multi-sample query (MAX_PIXEL_QUERY_SIZE). Rejected by
    # the model, so an oversized request costs a 422 rather than a parquet scan.
    samples: list[str] = Field(..., min_length=1, max_length=MAX_PIXEL_QUERY_SIZE)
    resolution: Resolution = "10kbp"
    # Bin-distance ceiling for a single-anchor cis neighborhood. Larger than the 500
    # cap on aggregated profile endpoints because this returns raw per-sample pixels
    # for one anchor, not an aggregate across a window.
    #
    # Was le=1_000_000, which is meaningless as a distance — the largest hg38 chromosome
    # is ~24,900 bins at 10kbp, so nothing beyond that can match — and actively harmful:
    # services.pixel_interactions.get_band_ids_for_distance materialises
    # list(range(max_bin_distance + 1)) and passes it to an is_in predicate, so a single
    # ~40-byte request built a million-element list, on an endpoint that allows 20
    # concurrent callers. 25_000 covers any real anchor query on any chromosome.
    #
    # The band list stays a superset of the true band ids (band_id = dist // BAND_BINS)
    # on purpose: services/region.py:232 records that the API cannot assume which
    # BAND_BINS a shard was written with, and narrowing it is how the 50kbp truncation
    # bug happened. `dist <= max_bin_distance` is what actually filters.
    max_bin_distance: int = Field(10, ge=0, le=25_000)


class PixelNeighborhoodRecord(PassthroughModel):
    """One cis contact involving the queried anchor bin.

    Mirrors the columns emitted by services.pixel_interactions.query_pixel_neighborhood
    (PascalCase passthrough). Value columns are nullable (NaN/Inf are cleaned to null).
    """
    AtlasID: str | None = None
    anchor_bin_id: int
    BinID1: int | None = None
    BinID2: int | None = None
    chrom1: str | None = None
    start1: int | None = None
    end1: int | None = None
    chrom2: str | None = None
    start2: int | None = None
    end2: int | None = None
    dist: int | None = None
    band_id: int | None = None
    RawCount: float | None = None
    BalancedCount: float | None = None
    KR_OE: float | None = None
