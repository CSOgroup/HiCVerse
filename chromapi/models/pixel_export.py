"""Request model for the region-mode pixel export.

Same selection model as the chromosome export — an explicit AtlasID list (a "group"
the frontend resolves from its sample picker) — output is Parquet only.
"""
from pydantic import BaseModel, Field

from models.chrom import Resolution


class PixelRegionExportRequest(BaseModel):
    """Region-mode pixel export: every pixel in a genomic region for the sample group."""
    atlas_ids: list[str] = Field(
        ..., description="Public AtlasID values, e.g. SCA00001.", examples=[["SCA00001"]]
    )
    chrom: str = Field(..., examples=["chr1"])
    start: int = Field(..., ge=0)
    end: int = Field(..., gt=0)
    resolution: Resolution = Resolution.r10kbp
