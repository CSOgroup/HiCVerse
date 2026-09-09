"""Promoter query response models.

Field names match exactly what the promoter endpoints emit (routers/promoters.py):
PascalCase for passthrough DataFrame columns, snake_case for API-derived wrapper
fields. All records extend PassthroughModel (extra="allow") so joined metadata
columns (AtlasCellLineage, AtlasCellType, ...) are never dropped from the response.
"""
from models.common import PassthroughModel


# ---- /query_promoter (raw high-res contacts) -------------------------------------
class PromoterContactRecord(PassthroughModel):
    """One raw promoter contact row. Value columns are nullable."""
    AtlasID: str | None = None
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


# ---- /query_promoter_profile (aggregated line profile) ---------------------------
class PromoterProfileRecord(PassthroughModel):
    relative_bin: int
    target_bin: int | None = None
    # Declared so it appears in the OpenAPI schema; PassthroughModel would
    # serialise it either way, which is how it can be present and invisible.
    target_chrom: str | None = None
    target_start: int | None = None
    target_end: int | None = None
    median_KR_OE: float | None = None
    log2_median_KR_OE: float | None = None
    n_contacts: int | None = None
    n_samples: int | None = None


class PromoterProfileResponse(PassthroughModel):
    gene_id: str
    filters: dict[str, str | None]
    n_samples: int
    samples: list[str]
    max_bin_distance: int
    n_bins: int
    data: list[PromoterProfileRecord]


# ---- /query_promoter_heatmap (per-sample matrix) ---------------------------------
class PromoterHeatmapRecord(PassthroughModel):
    """One per-sample, per-bin log2 KR_OE cell, plus passthrough metadata columns."""
    AtlasID: str
    target_bin: int | None = None
    # Declared so it appears in the OpenAPI schema; PassthroughModel would
    # serialise it either way, which is how it can be present and invisible.
    target_chrom: str | None = None
    target_start: int | None = None
    target_end: int | None = None
    relative_bin: int
    KR_OE: float | None = None
    log2_KR_OE: float | None = None


class PromoterHeatmapResponse(PassthroughModel):
    gene_id: str
    filters: dict[str, str | None]
    n_samples: int
    max_bin_distance: int
    data: list[PromoterHeatmapRecord]
