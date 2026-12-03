"""
Core logic for querying contact data for a genomic region.
"""

from typing import Iterable, Literal

import polars as pl
from fastapi import HTTPException

from state import state
from config import (
    MAX_PIXEL_QUERY_SIZE,
    MAX_REGION_SIZE,
    MAX_REGION_SIZE_BY_RESOLUTION,
    SUPPORTED_RESOLUTIONS,
)
from services.common import band_expressions, validate_query_chrom
from services.contacts import scan_contacts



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
    resolution: str,
    chrom: str,
    chromapi_ids: list[int],
    bin_min: int,
    bin_max: int,
    max_dist: int,
    max_band_id: int,
) -> pl.LazyFrame:
    return (
        scan_contacts(resolution, chrom, chromapi_ids)
        .filter(
            (pl.col("BinID1") >= bin_min)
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
            "raw_count",
            "balanced",
            "oe",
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
    """Uniform dtypes for responses and exports. A masked bin (NaN after balancing) or a
    chromosome that was not balanced comes back as null, not 0.0: 0.0 would read as "no
    contacts", which is a different statement (an absent pixel is the zero; a masked one has
    no value). raw_count has no such case."""
    return df.with_columns([
        pl.col("raw_count").fill_null(0).cast(pl.Int64),
        pl.col("balanced").cast(pl.Float64).fill_nan(None),
        pl.col("oe").cast(pl.Float64).fill_nan(None),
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
    value_col: Literal["raw_count", "balanced", "oe"] = "raw_count",
    clean: bool = True,
) -> pl.DataFrame:
    """clean=True (default) casts values and turns NaN (masked bins) into null; clean=False
    returns them as stored, for the group aggregate, which tells masked bins and unbalanced
    chromosomes apart itself. Either way a null balanced / oe is "no value", not zero contacts."""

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

    validate_resolution(resolution)
    df = (
        _scan_region_data(
            resolution=resolution,
            chrom=chrom,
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
            "raw_count",
            "balanced",
            "oe",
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



# (resolution, chrom, value_col) -> {ChromAPI_ID: balanced?}. Balancing is fixed per release
# and resolution, so the answer is cached for the life of the process.
_BALANCED: dict[tuple[str, str, str], dict[int, bool]] = {}


def _balanced_on_chromosome(chrom: str, resolution: str, value_col: str,
                            chromapi_ids: list[int]) -> dict[int, bool]:
    """Whether each sample has any balanced value on this chromosome at this resolution.

    Reads the diagonal only (dist == 0): a balanced chromosome has balanced diagonal bins,
    and an unbalanced one is null throughout. Against coverage.tsv at 10 kb this finds
    exactly its unbalanced samples (KR era: 22 on chr1, 70 on chr18 among 600) in < 1 s, where a full
    chromosome scan takes minutes. At 100 kb most of those samples *are* balanced (3 on
    chr1), so the check is per resolution. A sample with no diagonal rows at all is kept.
    """
    cache = _BALANCED.setdefault((resolution, chrom, value_col), {})
    todo = [i for i in dict.fromkeys(chromapi_ids) if i not in cache]
    if todo:
        got = (
            scan_contacts(resolution, chrom, todo)
            .filter(pl.col("dist") == 0)
            .group_by("ChromAPI_ID")
            .agg(pl.col(value_col).is_not_nan().fill_null(False).any().alias("ok"))
            .collect(engine="streaming")
        )
        found = {int(i): bool(ok) for i, ok in got.iter_rows()}
        for i in todo:
            cache[i] = found.get(i, True)
    return {i: cache[i] for i in chromapi_ids}

def aggregate_region_contacts(
    chrom: str,
    start: int,
    end: int,
    samples: list[str],
    resolution: Literal["10kbp", "50kbp", "100kbp"] = "50kbp",
    value_col: Literal["raw_count", "balanced", "oe"] = "oe",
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

    The group is every *requested* sample, minus those not balanced on this chromosome at
    this resolution (balancing can fail on whole chromosomes for some samples) --
    decided per chromosome by _balanced_on_chromosome, not by this window, so a sparse
    window or a masked region cannot change who is in the group. A sample that stored
    nothing in the window counts as zero. A null (masked bin) at one pixel only removes that
    sample from that pixel's denominator. Nulls reach this function only because it asks
    query_region_contacts for clean=False; the default path fills them with 0, which is what
    an earlier version of this function silently received.

    Every pixel of the window is returned, including those no sample stored (median 0).
    n_samples / n_contacts per pixel count the samples that observed a contact (value > 0).
    `median` is linear and may be 0; `log2_median` is null when it is 0, and `median` is
    null only where every group sample is masked.
    """
    requested, _ = _validate_region(chrom, start, end, resolution, samples, strict_size=True)
    requested = list(dict.fromkeys(requested))
    stats = {"n_requested": len(requested), "n_unbalanced": 0, "n_group": len(requested)}

    bounds = get_region_bin_bounds(chrom=chrom, start=start, end=end, resolution=resolution)
    if bounds is None:
        return pl.DataFrame(), stats
    bin_min, bin_max = bounds
    max_dist, _ = get_region_max_dist_and_band(bin_min, bin_max)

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
        df = pl.DataFrame(schema={"BinID1": pl.Int64, "BinID2": pl.Int64,
                                  "AtlasID": pl.Utf8, "_v": pl.Float64})
    else:
        v = pl.col(value_col).cast(pl.Float64)
        df = (df.filter(pl.col("AtlasID").is_in(requested))
                .select("BinID1", "BinID2", "AtlasID",
                        pl.when(v.is_nan()).then(None).otherwise(v).alias("_v")))

    # Unbalanced is a property of the sample's chromosome at this resolution, not of the
    # window: an unbalanced sample may store no pixel in a sparse window, and a balanced one may
    # have only masked (NaN) bins in it. Only samples without a single value here need the
    # chromosome-level answer.
    with_value = set(df.filter(pl.col("_v").is_not_null())["AtlasID"].unique().to_list())
    in_doubt = [a for a in requested if a not in with_value]
    unbalanced = set()
    if in_doubt and value_col != "raw_count":
        s2id = get_sample_to_id()
        ok = _balanced_on_chromosome(chrom, resolution, value_col, [int(s2id[a]) for a in in_doubt])
        unbalanced = {a for a in in_doubt if not ok[int(s2id[a])]}
    n_group = len(requested) - len(unbalanced)
    stats.update(n_unbalanced=len(unbalanced), n_group=n_group)
    if n_group == 0:
        return pl.DataFrame(), stats

    # Median over the pixel's group: everyone balanced, minus samples with a null (masked
    # bin) at this pixel; those that stored nothing count as 0. From the sorted observed
    # values and the zero count, the median's two positions are read directly -- no list of
    # zeros is built (a 600-sample group over 20k pixels would be ~12M floats).
    observed = pl.col("_v") > 0
    zeros = pl.col("_n") - pl.col("_vals").list.len()

    def _at(pos: pl.Expr) -> pl.Expr:
        # Both branches are evaluated for every row; out-of-range indices must yield null.
        return (pl.when(pos < zeros).then(pl.lit(0.0))
                .otherwise(pl.col("_vals").list.get(pos - zeros, null_on_oob=True)))

    agg = (
        df.filter(~pl.col("AtlasID").is_in(list(unbalanced)))
        .group_by(["BinID1", "BinID2"])
        .agg([
            pl.col("_v").filter(observed).sort().alias("_vals"),
            pl.col("_v").is_null().sum().cast(pl.Int64).alias("_nulls"),
            observed.sum().cast(pl.UInt32).alias("n_contacts"),
            pl.col("AtlasID").filter(observed).n_unique().cast(pl.UInt32).alias("n_samples"),
        ])
    )

    # Every pixel of the window, not only those someone stored: a pixel no sample saw has a
    # group median of 0 too, and leaving it out drew it as missing data exactly where
    # contacts are sparsest (and a window with no rows at all as entirely missing).
    bins = get_bin_table(resolution).filter(pl.col("BinID").is_between(bin_min, bin_max))
    grid = (
        bins.select(pl.col("BinID").alias("BinID1"), pl.col("chrom").alias("chrom1"),
                    pl.col("start").alias("start1"), pl.col("end").alias("end1"))
        .join(bins.select(pl.col("BinID").alias("BinID2"), pl.col("chrom").alias("chrom2"),
                          pl.col("start").alias("start2"), pl.col("end").alias("end2")),
              how="cross")
        .with_columns((pl.col("BinID2") - pl.col("BinID1")).alias("dist"))
        .filter((pl.col("dist") >= 0) & (pl.col("dist") <= max_dist))
    )

    out = (
        grid.join(agg.with_columns(pl.col("BinID1").cast(grid.schema["BinID1"]),
                                   pl.col("BinID2").cast(grid.schema["BinID2"])),
                  on=["BinID1", "BinID2"], how="left")
        .with_columns(
            pl.col("_vals").fill_null(pl.lit([], dtype=pl.List(pl.Float64))),
            pl.col("_nulls").fill_null(0),
            pl.col("n_contacts").fill_null(0),
            pl.col("n_samples").fill_null(0),
        )
        .with_columns(_n=pl.lit(n_group, dtype=pl.Int64) - pl.col("_nulls"))
        .with_columns(
            pl.when(pl.col("_n") > 0)
            .then((_at((pl.col("_n") - 1) // 2) + _at(pl.col("_n") // 2)) / 2)
            .otherwise(None)                         # every group sample masked here: no data
            .alias("median")
        )
        .with_columns(
            pl.when(pl.col("median") > 0)
            .then(pl.col("median").log(base=2))
            .otherwise(None)
            .alias("log2_median")
        )
        .drop("_vals", "_nulls", "_n")
        .sort("dist", "BinID1")
    )
    return out, stats


def group_median_profile(
    contacts: pl.DataFrame,
    keys: list[str],
    value_col: str,
    samples: list[str],
    chrom: str,
    resolution: str,
) -> tuple[pl.DataFrame, dict]:
    """Group median per `keys` (e.g. a profile's target bin) with absent pixels counted as zero
    contacts -- the rule aggregate_region_contacts applies to region windows, for the anchored
    profiles (promoter, intact L1).

    `contacts` holds the stored rows (AtlasID, keys, value_col). Each sample is first reduced to
    one value per key (the median of its stored pixels there: a gene may have several promoter
    bins), as the per-sample heatmap shows it. Then, per key, the group is every requested sample
    minus those not balanced on this chromosome at this resolution; a sample that stored nothing
    there counts as 0; a null (masked bin) only removes that sample from that key's denominator.

    The median over stored rows only, used before, was biased upward with distance (sparse
    storage: at long range most samples have no contact and simply had no row) and more so for
    deeper groups. Returns (frame with median_<value_col>, n_contacts, n_samples per key, stats);
    n_contacts / n_samples count stored pixels / samples with a value > 0.
    """
    requested = list(dict.fromkeys(samples))
    stats = {"n_requested": len(requested), "n_unbalanced": 0, "n_group": len(requested)}
    out_col = f"median_{value_col}"
    v = pl.col(value_col).cast(pl.Float64)
    rows = (contacts.filter(pl.col("AtlasID").is_in(requested))
            .with_columns(pl.when(v.is_nan() | v.is_infinite()).then(None).otherwise(v).alias("_v")))

    counts = rows.group_by(keys).agg(
        (pl.col("_v") > 0).sum().cast(pl.UInt32).alias("n_contacts"),
        pl.col("AtlasID").filter(pl.col("_v") > 0).n_unique().cast(pl.UInt32).alias("n_samples"),
    )
    per_sample = rows.group_by([*keys, "AtlasID"]).agg(pl.col("_v").median().alias("_v"))

    with_value = set(per_sample.filter(pl.col("_v").is_not_null())["AtlasID"].unique().to_list())
    in_doubt = [a for a in requested if a not in with_value]
    unbalanced: set[str] = set()
    if in_doubt and value_col != "raw_count":
        s2id = state.SAMPLE_TO_ID
        ids = {a: int(s2id[a]) for a in in_doubt if a in s2id}
        ok = _balanced_on_chromosome(chrom, resolution, value_col, list(ids.values())) if ids else {}
        unbalanced = {a for a, i in ids.items() if not ok.get(i, True)}
    n_group = len(requested) - len(unbalanced)
    stats.update(n_unbalanced=len(unbalanced), n_group=n_group)

    observed = pl.col("_v") > 0
    zeros = pl.col("_n") - pl.col("_vals").list.len()

    def _at(pos: pl.Expr) -> pl.Expr:
        return (pl.when(pos < zeros).then(pl.lit(0.0))
                .otherwise(pl.col("_vals").list.get(pos - zeros, null_on_oob=True)))

    out = (
        per_sample.filter(~pl.col("AtlasID").is_in(list(unbalanced)))
        .group_by(keys)
        .agg(pl.col("_v").filter(observed).sort().alias("_vals"),
             pl.col("_v").is_null().sum().cast(pl.Int64).alias("_nulls"))
        .with_columns(_n=pl.lit(n_group, dtype=pl.Int64) - pl.col("_nulls"))
        .with_columns(
            pl.when(pl.col("_n") > 0)
            .then((_at((pl.col("_n") - 1) // 2) + _at(pl.col("_n") // 2)) / 2)
            .otherwise(None)
            .alias(out_col))
        .drop("_vals", "_nulls", "_n")
        .join(counts, on=keys, how="left")
    )
    return out, stats
