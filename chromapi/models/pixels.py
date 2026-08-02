# models/pixels.py
from pydantic import BaseModel, Field
from models.common import Resolution, PassthroughModel

class PixelAnchor(BaseModel):
    chrom: str = Field(..., examples=["chr1"])
    start: int = Field(..., ge=0, examples=[827232])
    end: int = Field(..., ge=0, examples=[827840])


class PixelNeighborhoodRequest(BaseModel):
    anchor: PixelAnchor
    samples: list[str]
    resolution: Resolution = "10kbp"
    # Bin-distance ceiling for a single-anchor cis neighborhood. Larger than the 500
    # cap on aggregated profile endpoints because this returns raw per-sample pixels
    # for one anchor, not an aggregate across a window.
    max_bin_distance: int = Field(10, ge=0, le=1_000_000)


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
