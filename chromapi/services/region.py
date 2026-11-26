"""
Core logic for querying contact data for a genomic region.
"""

from typing import Iterable, Literal

import polars as pl
from fastapi import HTTPException

from state import state
from config import (
    MAX_PIXEL_QUERY_SIZE,
    PARQUET_GROUP_SIZE,
    MAX_REGION_SIZE,
    MAX_REGION_SIZE_BY_RESOLUTION,
    PQ_DB,
    SUPPORTED_RESOLUTIONS,
    USE_S3,
    POLARS_S3_OPTIONS,
)
from services.common import band_expressions, join_uri, grouped_parquet_path, validate_query_chrom



# --------------------------------------------------
# STATE HELPERS
# --------------------------------------------------
def ensure_state_loaded() -> None:
    if state.M_main is None or not state.BIN_TABLES:
        state.load()


def get_bin_table(resolution: str) -> pl.DataFrame:
    ensure_state_loaded()

    if resolution not in state.BIN_TABLES:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported resolution: {resolution}",
        )

    return state.BIN_TABLES[resolution]


def get_meta_small() -> pl.DataFrame:
    ensure_state_loaded()

    return state.M_main.select([
        "ChromAPI_ID",
        "AtlasID",
        "AtlasCellLineage",
    ])


def get_sample_to_id() -> dict[str, int]:
    ensure_state_loaded()
    return state.SAMPLE_TO_ID


# --------------------------------------------------
# HELPERS
# --------------------------------------------------

def parse_samples(samples: str | Iterable[str]) -> list[str]:
    if isinstance(samples, str):
        samples = samples.split(",")

    return [str(s).strip() for s in samples if str(s).strip()]


def validate_resolution(resolution: str) -> None:
    if resolution not in SUPPORTED_RESOLUTIONS:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Unsupported resolution: {resolution}. "
                f"Supported: {sorted(SUPPORTED_RESOLUTIONS)}"
            ),
        )


def group_num_from_id(chromapi_id: int, resolution: str) -> int:
    return chromapi_id // PARQUET_GROUP_SIZE[resolution]


def get_group_files(
    chrom: str,
    chromapi_ids: list[int],
    resolution: str,
) -> list[str]:
    validate_resolution(resolution)

    group_size = PARQUET_GROUP_SIZE[resolution]

    return sorted({
        grouped_parquet_path(join_uri(PQ_DB, resolution), chrom, cid, group_size)
        for cid in chromapi_ids
    })


def get_region_bin_bounds(
    chrom: str,
    start: int,
    end: int,
    resolution: str,
) -> tuple[int, int] | None:
    validate_resolution(resolution)

    bins = (
        get_bin_table(resolution)
        .filter(
            (pl.col("chrom") == chrom)
            & (pl.col("start") < end)
            & (pl.col("end") > start)
        )
        .select("BinID")
    )

    if bins.height == 0:
        return None

    ids = bins.get_column("BinID")

    return int(ids.min()), int(ids.max())


def get_region_max_dist_and_band(
    bin_min: int,
    bin_max: int,
) -> tuple[int, int]:
    max_dist = int(bin_max - bin_min)

    if max_dist < 0:
        raise HTTPException(
            status_code=400,
            detail="Invalid bin bounds",
        )

    return max_dist, max_dist // 10


def _validate_region(
    chrom: str,
    start: int,
    end: int,
    resolution: str,
    samples: str | Iterable[str],
    strict_size: bool = False,
    max_samples: int | None = None,
) -> tuple[list[str], list[int]]:
    validate_resolution(resolution)
    validate_query_chrom(chrom)

    sample_to_id = get_sample_to_id()
    sample_list = parse_samples(samples)

    if not sample_list:
        raise HTTPException(
            status_code=400,
            detail="No samples provided",
        )

    # Cap the sample count before anything is scanned. /regionSlice accepted an unbounded
    # comma list, so one request could ask for the whole atlas across a 50 Mb region — the
    # loadtest note in core/limits.py measures ~1.2 GB resident per in-flight query at 426
    # samples over 10 Mb, and heavy_semaphore lets two of those run at once.
    if max_samples is not None and len(sample_list) > max_samples:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Too many samples: {len(sample_list)}. Max {max_samples} per region query "
                "— narrow the selection or use a coarser resolution."
            ),
        )

    if start >= end:
        raise HTTPException(
            status_code=400,
            detail="start must be less than end",
        )

    limit = MAX_REGION_SIZE_BY_RESOLUTION.get(resolution, MAX_REGION_SIZE) if strict_size else MAX_REGION_SIZE
    if (end - start) > limit:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Region too large for {resolution}: "
                f"{(end - start) // 1_000} kb requested, max {limit // 1_000} kb"
                + (" (200 bins)" if strict_size else "")
            ),
        )

    missing = [s for s in sample_list if s not in sample_to_id]

    if missing:
        raise HTTPException(
            status_code=404,
            detail=f"Unknown samples: {', '.join(missing[:10])}",
        )

    chromapi_ids = [int(sample_to_id[s]) for s in sample_list]

    return sample_list, chromapi_ids


# --------------------------------------------------
# SCAN
# --------------------------------------------------

def _scan_region_data(
    paths: list[str],
    chromapi_ids: list[int],
    bin_min: int,
    bin_max: int,
    max_dist: int,
    max_band_id: int,
) -> pl.LazyFrame:
    return (
        pl.scan_parquet(paths, storage_options=POLARS_S3_OPTIONS if USE_S3 else None)
        .filter(
            pl.col("ChromAPI_ID").is_in(chromapi_ids)
            & (pl.col("BinID1") >= bin_min)
            & (pl.col("BinID1") <= bin_max)
            & (pl.col("BinID2") >= bin_min)
            & (pl.col("BinID2") <= bin_max)
            & (pl.col("dist") <= max_dist)
            # NOTE: no band_id predicate here on purpose.
            #
            # band_id is a derived bucket, dist // BAND_BINS, and the API cannot assume
            # which BAND_BINS a given shard was written with. The 50kbp plane currently in
            # object storage uses dist // 5, while the pipeline's current merge_to_pq.py
            # uses dist // 10 (as do the 10kbp and 100kbp planes). Filtering
            # `band_id <= max_dist // 10` against // 5 data silently truncates every query
            # at dist = 5 * (max_dist // 10) + 4 — measured as a hard cliff at dist 49 over
            # a 5 Mb window and at dist 14 over a 1.1 Mb window, both matching that formula
            # exactly. Contacts beyond it were dropped with no error, and rendered as
            # missing cells in the corner furthest from the diagonal.
            #
            # `dist <= max_dist` above is exact and sufficient on its own; the band
            # predicate only ever existed to help row-group pruning. Correctness first:
            # a pruning hint that depends on an unversioned encoding convention is not
            # safe to apply. Reinstate only if band_id is versioned or guaranteed.
        )
        # Derived, not read: release 2's shards do not store these columns at all, and
        # release 1's store two different divisors under one name. band_expressions()
        # fixes it at dist // 10 for every release. See services/common.py.
        .with_columns(band_expressions())
        .select([
            "BinID1",
            "BinID2",
            "dist",
            "band_id",
            "band_bucket",
            "RawCount",
            "BalancedCount",
            "KR_OE",
            "ChromAPI_ID",
        ])
    )


def _annotate_region(
    df: pl.DataFrame,
    resolution: str,
) -> pl.DataFrame:
    bins = get_bin_table(resolution)
    meta_small = get_meta_small()

    bins1 = bins.rename({
        "BinID": "BinID1",
        "chrom": "chrom1",
        "start": "start1",
        "end": "end1",
    })

    bins2 = bins.rename({
        "BinID": "BinID2",
        "chrom": "chrom2",
        "start": "start2",
        "end": "end2",
    })

    return (
        df
        .join(meta_small, on="ChromAPI_ID", how="left")
        .join(bins1, on="BinID1", how="left")
        .join(bins2, on="BinID2", how="left")
    )


def _clean_numeric(df: pl.DataFrame) -> pl.DataFrame:
    return df.with_columns([
        pl.col("RawCount").fill_null(0).cast(pl.Int64),

        pl.when(
            pl.col("BalancedCount").is_null()
            | pl.col("BalancedCount").is_nan()
        )
        .then(0.0)
        .otherwise(pl.col("BalancedCount"))
        .cast(pl.Float64)
        .alias("BalancedCount"),

        pl.when(
            pl.col("KR_OE").is_null()
            | pl.col("KR_OE").is_nan()
        )
        .then(0.0)
        .otherwise(pl.col("KR_OE"))
        .cast(pl.Float64)
        .alias("KR_OE"),
    ])


# --------------------------------------------------
# MAIN API FUNCTION
# --------------------------------------------------

def query_region_contacts(
    chrom: str,
    start: int,
    end: int,
    samples: str | list[str],
    resolution: Literal["10kbp", "50kbp", "100kbp"] = "10kbp",
    format: Literal["long", "wide"] = "long",
    value_col: Literal["RawCount", "BalancedCount", "KR_OE"] = "RawCount",
    clean: bool = True,
) -> pl.DataFrame:
    """clean=False keeps null/NaN values as they are stored instead of filling them with 0.
    The aggregation needs that: a null KR_OE marks a chromosome that was not balanced,
    which is not the same as zero contacts."""

    # strict_size + max_samples: this is the public /regionSlice path, and both caps were
    # missing here while every comparable endpoint applied them. strict_size picks
    # MAX_REGION_SIZE_BY_RESOLUTION (200 bins per axis) instead of the flat 50 Mb fallback.
    # aggregate_region_contacts already validated strictly before calling us, so the
    # double validation is consistent rather than conflicting.
    _, chromapi_ids = _validate_region(
        chrom=chrom,
        start=start,
        end=end,
        resolution=resolution,
        samples=samples,
        strict_size=True,
        max_samples=MAX_PIXEL_QUERY_SIZE,
    )

    bounds = get_region_bin_bounds(
        chrom=chrom,
        start=start,
        end=end,
        resolution=resolution,
    )

    if bounds is None:
        return pl.DataFrame()

    bin_min, bin_max = bounds
    max_dist, max_band_id = get_region_max_dist_and_band(bin_min, bin_max)

    paths = get_group_files(
        chrom=chrom,
        chromapi_ids=chromapi_ids,
        resolution=resolution,
    )

    if not paths:
        return pl.DataFrame()

    df = (
        _scan_region_data(
            paths=paths,
            chromapi_ids=chromapi_ids,
            bin_min=bin_min,
            bin_max=bin_max,
            max_dist=max_dist,
            max_band_id=max_band_id,
        )
        .collect(engine="streaming")
    )

    if df.is_empty():
        return df

    if clean:
        df = _clean_numeric(df)
    df = _annotate_region(df, resolution)

    if format == "long":
        return df.select([
            # BinIDs stay in the long form. They were dropped here while the wide form
            # kept them, so the default response could not be joined back to a
            # chromosome export or to any BinID-keyed analysis without re-deriving the
            # bins — and they are not derivable (services/common.attach_bin_loci).
            "BinID1",
            "BinID2",
            "chrom1",
            "start1",
            "end1",
            "chrom2",
            "start2",
            "end2",
            "dist",
            "band_id",
            "band_bucket",
            "RawCount",
            "BalancedCount",
            "KR_OE",
            "AtlasID",
            "AtlasCellLineage",
        ])

    if format == "wide":
        return df.pivot(
            values=value_col,
            index=[
                "BinID1",
                "BinID2",
                "chrom1",
                "start1",
                "end1",
                "chrom2",
                "start2",
                "end2",
                "dist",
                "band_id",
                "band_bucket",
            ],
            on="AtlasID",
        )

    raise HTTPException(
        status_code=400,
        detail=f"Unsupported format: {format}",
    )


def aggregate_region_contacts(
    chrom: str,
    start: int,
    end: int,
    samples: list[str],
    resolution: Literal["10kbp", "50kbp", "100kbp"] = "50kbp",
    value_col: Literal["RawCount", "BalancedCount", "KR_OE"] = "KR_OE",
) -> tuple[pl.DataFrame, dict]:
    """Aggregate contacts for a region across samples: the median per bin pair over the
    whole group, with a pixel a sample did not store counted as zero contacts.

    Returns (per-pixel frame, group stats). The stats say which group the medians were
    taken over: {"n_requested", "n_unbalanced", "n_group"}.

    Hi-C is stored sparse: a pixel with no contacts has no row. The median used to be taken
    only over the rows present, i.e. over the samples that happened to see a contact there.
    Near the diagonal nearly every sample does; at long range at 10 kb it is badly biased.
    Measured on 50 samples, chr1 10 kb: +27% at 200-500 kb, +117% at 0.5-1 Mb, and at
    1-2 Mb a median of 1.29 where 33 of the 50 samples had no contact (true median 0). In a
    group comparison the bias also differs with sequencing depth, so it could show as an
    A-vs-B difference.

    The group is every *requested* sample, minus those not balanced on this chromosome --
    rows present but every value null/NaN (KR fails silently on whole chromosomes for some
    release-2 samples). A requested sample with no rows in the window stays in: it saw
    nothing here, which is zero. A single null pixel in an otherwise balanced sample only
    removes that sample from that pixel's denominator. Nulls reach this function only
    because it asks query_region_contacts for clean=False; the default path fills them with
    0, which is what an earlier version of this function silently received.

    n_samples / n_contacts per pixel count the samples that observed a contact (value > 0).
    `median` is linear and may be 0; `log2_median` is null when the median is 0.
    """
    requested, _ = _validate_region(chrom, start, end, resolution, samples, strict_size=True)
    requested = list(dict.fromkeys(requested))
    stats = {"n_requested": len(requested), "n_unbalanced": 0, "n_group": len(requested)}

    df = query_region_contacts(
        chrom=chrom,
        start=start,
        end=end,
        samples=requested,
        resolution=resolution,
        format="long",
        value_col=value_col,
        clean=False,
    )

    if df.is_empty():
        return pl.DataFrame(), stats

    v = pl.col(value_col).cast(pl.Float64)
    df = (df.filter(pl.col("AtlasID").is_in(requested))   # the group is what was asked for
            .with_columns(_v=pl.when(v.is_nan()).then(None).otherwise(v)))

    usable = df.group_by("AtlasID").agg(pl.col("_v").is_not_null().any().alias("ok"))
    unbalanced = usable.filter(~pl.col("ok"))["AtlasID"].to_list()
    n_group = len(requested) - len(set(unbalanced) & set(requested))
    stats.update(n_unbalanced=len(requested) - n_group, n_group=n_group)
    if n_group == 0:
        return pl.DataFrame(), stats

    observed = pl.col("_v") > 0
    # Grouped on the BinIDs and chromosomes as well as the coordinates. The rows are one bin
    # pair each, and they were carrying start/end only: no chrom (so a row could not say
    # which chromosome it was on) and no BinID (so the aggregate could not be joined to a
    # per-sample slice or an export of the same region). Both are constant within a group,
    # so grouping by them changes no row and no value.
    out = (
        df.filter(~pl.col("AtlasID").is_in(unbalanced))
        .group_by(["BinID1", "BinID2", "chrom1", "chrom2",
                   "start1", "end1", "start2", "end2", "dist"])
        .agg([
            pl.col("_v").filter(observed).alias("_vals"),
            pl.col("_v").is_null().sum().alias("_nulls"),
            observed.sum().cast(pl.UInt32).alias("n_contacts"),
            pl.col("AtlasID").filter(observed).n_unique().cast(pl.UInt32).alias("n_samples"),
        ])
        # The pixel's group: everyone balanced, minus samples with a null at this pixel.
        # Its values: what was observed, padded with zeros for everyone else.
        .with_columns(_n=pl.lit(n_group, dtype=pl.Int64) - pl.col("_nulls").cast(pl.Int64))
        .with_columns(
            pl.concat_list([
                pl.col("_vals"),
                pl.lit(0.0).repeat_by((pl.col("_n") - pl.col("_vals").list.len()).clip(0)),
            ]).list.median().alias("median")
        )
        .with_columns(
            pl.when(pl.col("median") > 0)
            .then(pl.col("median").log(base=2))
            .otherwise(None)
            .alias("log2_median")
        )
        .drop("_vals", "_nulls", "_n")
        .sort("dist")
    )
    return out, stats
