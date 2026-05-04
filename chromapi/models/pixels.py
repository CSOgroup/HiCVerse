# models/pixels.py
from typing import Literal
from pydantic import BaseModel, Field
from models.common import Resolution

class PixelAnchor(BaseModel):
    chrom: str = Field(..., examples=["chr1"])
    start: int = Field(..., ge=0, examples=[827232])
    end: int = Field(..., ge=0, examples=[827840])


class PixelNeighborhoodRequest(BaseModel):
    anchor: PixelAnchor
    samples: list[str]
    resolution: Resolution = "10kbp"
    max_bin_distance: int = Field(10, ge=0, le=1_000_000)


class PixelNeighborhoodRecord(BaseModel):
    AtlasID: str | None = None
    anchor_bin_id: int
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

