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

    # Whether to write chrom1/start1/end1/chrom2/start2/end2 beside the BinIDs.
    #
    # Kept, and defaulted on, because the saving is real: measured on release 2 with
    # zstd, dropping them takes chr22 at 10kbp from 29.4 MB to 19.4 MB (-34%), chr1 at
    # 100kbp from 92.9 to 70.6 (-24%), chr22 at 100kbp from 7.2 to 6.3 (-12%). The rows
    # are bin *pairs*, so start2 cycles rather than ascending and does not delta-encode
    # away.
    #
    # Turning it off is safe in a way it was not before: BinID1/BinID2 are now always
    # written, so the file is still complete — it just needs bins_{resolution}.tsv from
    # GET /api/v1/bins/tables/{resolution} to resolve. Do NOT compute those bins
    # yourself; chrY and chrM are absent and the final partial bin of each chromosome is
    # kept at 10kbp and 100kbp but trimmed at 50kbp, so an inferred rule drifts by up to
    # 22 bins.
    resolve_loci: bool = True
