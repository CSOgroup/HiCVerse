"""Request models for the metadata-selected pixel/loop export.

Mirrors the chromosome export, but the sample set is chosen by metadata filters
(a "group") rather than an explicit AtlasID list, and output is Parquet only.
"""
from pydantic import BaseModel, Field

from models.chrom import Resolution


class MetadataGroupFilters(BaseModel):
    """Metadata filters that resolve to the sample group (all optional; same set as
    compare_groups). An empty filter set matches every sample and will be rejected by
    the per-export sample cap."""
    AtlasCellLineage: str | None = None
    AtlasCellType: str | None = None
    AtlasOrgan: str | None = None
    DiseaseType: str | None = None
    CancerType: str | None = None
    AtlasSampleType: str | None = None


class PixelRegionExportRequest(MetadataGroupFilters):
    """Region-mode pixel export: every pixel in a genomic region for the group."""
    chrom: str = Field(..., examples=["chr1"])
    start: int = Field(..., ge=0)
    end: int = Field(..., gt=0)
    resolution: Resolution = Resolution.r10kbp
