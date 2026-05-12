"""
Chromosome export request and response models.
"""
from enum import Enum
from typing import List
from pydantic import BaseModel, Field


class Resolution(str, Enum):
    r10kbp = "10kbp"
    r50kbp = "50kbp"
    r100kbp = "100kbp"


class ValueColumn(str, Enum):
    raw = "RawCount"
    balanced = "BalancedCount"
    kr_oe = "KR_OE"

class ChromosomeExportRequest(BaseModel):
    resolution: Resolution
    chrom: str = Field(..., examples=["chr1"])
    atlas_ids: List[str] = Field(
        ...,
        description="Public AtlasID values, e.g. SCA00001, SCA00002.",
        examples=[["SCA00001", "SCA00002"]],
    )

    values: List[ValueColumn] = Field(
        default_factory=lambda: [
            ValueColumn.raw,
            ValueColumn.balanced,
            ValueColumn.kr_oe,
        ]
    )

    resolve_loci: bool = True


class ChromosomeExportResponse(BaseModel):
    export_id: str
    status: str
    n_rows: int
    n_samples: int
    file_name: str
    download_url: str
