from typing import Literal
from pydantic import BaseModel, Field


PromoterValue = Literal["RawCount", "BalancedCount", "KR_OE"]

PromoterAnnotation = Literal[
    "AtlasCellLineage",
    "AtlasCellType",
    "DiseaseType",
    "CancerType",
    "AtlasSampleType",
]


class PromoterHeatmapRecord(BaseModel):
    AtlasID: str
    target_bin: int
    target_start: int | None = None
    target_end: int | None = None
    relative_bin: int
    n_contacts: int = 0

    RawCount: float | None = None
    BalancedCount: float | None = None
    KR_OE: float | None = None

    log2_RawCount: float | None = None
    log2_BalancedCount: float | None = None
    log2_KR_OE: float | None = None


class PromoterSampleAnnotation(BaseModel):
    AtlasID: str
    AtlasCellLineage: str | None = None
    AtlasCellType: str | None = None
    DiseaseType: str | None = None
    CancerType: str | None = None
    AtlasSampleType: str | None = None


class PromoterHeatmapResponse(BaseModel):
    gene_id: str
    value: PromoterValue
    cohort_filters: dict[str, str | None]
    annotations: list[PromoterAnnotation]
    n_samples: int
    samples: list[PromoterSampleAnnotation]
    max_bin_distance: int
    n_rows: int
    data: list[PromoterHeatmapRecord]
