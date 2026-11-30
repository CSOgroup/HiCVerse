"""Response models for the analytical query endpoints (regions, compartments,
transposable) and small fixed responses (autocomplete, health).

Wrapper fields are snake_case; passthrough DataFrame columns keep their PascalCase
names. Records extend PassthroughModel (extra="allow"), so any extra Polars column
(e.g. band_bucket) is serialized even though it isn't declared here.
"""
from models.common import PassthroughModel


# ---- regions/compare_groups ------------------------------------------------------
class RegionContactRecord(PassthroughModel):
    # BinID1/BinID2 are declared, not merely passed through: PassthroughModel serialises
    # undeclared fields, so they reached the payload but were invisible in
    # /api/openapi.json — a client generated from the schema would not know the
    # identifiers exist.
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
    AtlasID: str | None = None
    AtlasCellLineage: str | None = None


class RegionAggregateRecord(PassthroughModel):
    """One bin pair of a /regions/compare_groups aggregate.

    Separate from RegionContactRecord, which describes a per-sample contact row: this one
    has no AtlasID or raw counts, and carries n_contacts / n_samples / log2_median that
    the record model never had. They were sharing a model that matched neither.
    """
    BinID1: int | None = None
    BinID2: int | None = None
    chrom1: str | None = None
    start1: int | None = None
    end1: int | None = None
    chrom2: str | None = None
    start2: int | None = None
    end2: int | None = None
    dist: int | None = None
    n_contacts: int | None = None
    n_samples: int | None = None      # samples that observed a contact at this pixel
    median: float | None = None       # group median, linear; 0 = most samples saw nothing
    log2_median: float | None = None  # null when median is 0


class RegionGroup(PassthroughModel):
    label: str
    n_samples: int          # samples the medians were taken over
    n_requested: int | None = None
    n_unbalanced: int | None = None   # requested samples left out: KR null on this chromosome
    filters: dict[str, str | None]
    data: list[RegionAggregateRecord]


class RegionCompareResponse(PassthroughModel):
    chrom: str
    start: int
    end: int
    resolution: str
    group_a: RegionGroup
    group_b: RegionGroup


# ---- compartments/rank_profile + compare_rank ------------------------------------
class RankRecord(PassthroughModel):
    start: int
    end: int
    mean_rank: float | None = None
    std_rank: float | None = None
    n_samples: int | None = None


class RankProfileResponse(PassthroughModel):
    chrom: str
    resolution: str
    label: str
    n_samples: int
    n_matched: int
    data: list[RankRecord]


class RankGroup(PassthroughModel):
    label: str
    n_samples: int
    n_matched: int
    data: list[RankRecord]


class RankCompareResponse(PassthroughModel):
    chrom: str
    resolution: str
    group_a: RankGroup
    group_b: RankGroup


# ---- compartments/region + compartments/chrom (long / json shape) ----------------
class SubcompRecord(PassthroughModel):
    """One Calder subcompartment row (long format). Extra Calder columns pass through.

    Typed for the default `long`/`json` responses; the `wide` pivot and `csv` download
    return dynamic-column / file payloads and bypass this model in the router.
    """
    AtlasID: str | None = None
    chrom: str | None = None
    start: int | None = None
    end: int | None = None
    Rank: float | None = None


# ---- transposable/query_l1intact_profile -----------------------------------------
class L1ProfileResponse(PassthroughModel):
    uid: str
    filters: dict[str, str | None]
    n_samples: int
    samples: list[str]
    max_bin_distance: int
    n_bins: int
    data: list[dict]


# ---- small fixed responses -------------------------------------------------------
class GeneAutocompleteResponse(PassthroughModel):
    query: str
    genes: list[str]


class L1AutocompleteResponse(PassthroughModel):
    query: str
    uids: list[str]


class HealthResponse(PassthroughModel):
    status: str
    service: str
    version: str
