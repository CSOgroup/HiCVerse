"""
Chromosome export request model.
"""
from typing import List
from pydantic import BaseModel, Field

from models.common import Resolution, ValueColumn


class ChromosomeExportRequest(BaseModel):
    resolution: Resolution = Field(..., examples=["50kbp"])
    chrom: str = Field(..., examples=["chr1"])
    atlas_ids: List[str] = Field(
        ...,
        description="Public AtlasID values, e.g. SCA00001, SCA00002.",
        examples=[["SCA00001", "SCA00002"]],
    )

    values: List[ValueColumn] = Field(
        default_factory=lambda: ["RawCount", "BalancedCount", "KR_OE"],
    )

    resolve_loci: bool = True
