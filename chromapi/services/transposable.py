"""
Service for querying intact L1 transposable element contact profiles.

Uses the generic pixel-neighborhood query engine from pixel_interactions,
anchored via the L1INTACT_LOOKUP table (UID → 10kbp BinID).
"""
from typing import Iterable

import polars as pl
from fastapi import HTTPException

from state import state
from services.common import attach_bin_loci, parse_samples
from services.region import group_median_profile
from services.pixel_interactions import (
    ensure_metadata_loaded,
    load_bins,
    query_anchor_neighborhood,
)


def resolve_l1intact_anchor(uid: str) -> tuple[str, list[int]]:
    ensure_metadata_loaded()

    if uid not in state.L1INTACT_LOOKUP:
        raise HTTPException(404, f"Unknown intact L1 UID: {uid}")

    bin_id = int(state.L1INTACT_LOOKUP[uid])
    bins = load_bins("10kbp")

    hit = bins.filter(pl.col("BinID") == bin_id).select("chrom")
    if hit.is_empty():
        raise HTTPException(404, f"No chromosome found for BinID {bin_id}")

    chrom = hit["chrom"][0]
    return chrom, [bin_id]


def query_l1intact_contact_profile(
    uid: str,
    samples: str | Iterable[str],
    max_bin_distance: int = 100,
    value: str = "oe",
) -> pl.DataFrame:

    chrom, anchor_bins = resolve_l1intact_anchor(uid)
    anchor_bin = anchor_bins[0]

    contacts = query_anchor_neighborhood(
        chrom=chrom,
        anchor_bin_ids=anchor_bins,
        samples=samples,
        resolution="10kbp",
        max_bin_distance=max_bin_distance,
        values=[value],
    )

    if contacts.is_empty():
        return contacts

    profile = (
        contacts
        .with_columns([
            pl.when(pl.col("BinID1") == anchor_bin)
            .then(pl.col("BinID2"))
            .otherwise(pl.col("BinID1"))
            .alias("target_bin"),
        ])
        .with_columns([
            (pl.col("target_bin") - anchor_bin).alias("relative_bin"),
        ])
    )
    # Median over the whole group with absent pixels as zero, as for promoters and regions.
    profile, _ = group_median_profile(profile, ["target_bin", "relative_bin"], value,
                                      parse_samples(samples), chrom, "10kbp")
    profile = (
        profile
        .with_columns([
            pl.when(pl.col(f"median_{value}") > 0)
            .then(pl.col(f"median_{value}").log(base=2))
            .otherwise(None)
            .alias(f"log2_median_{value}"),
            pl.lit(uid).alias("l1_uid"),
            pl.lit(anchor_bin).alias("anchor_bin"),
        ])
        .sort("relative_bin")
    )

    # This response used to be the one place that returned nothing but BinIDs —
    # target_bin, anchor_bin and relative_bin, with no coordinate at any level — so a
    # caller could not say where a point on the profile was without the bin table, and
    # the bin table is not reconstructable (see services/common.attach_bin_loci).
    # Both bins get coordinates: the target because it moves along the profile, and the
    # anchor because the element's own locus is what a reader needs to place the profile.
    profile = attach_bin_loci(
        profile, "10kbp",
        on="target_bin", chrom="target_chrom", start="target_start", end="target_end",
    )
    return attach_bin_loci(
        profile, "10kbp",
        on="anchor_bin", chrom="anchor_chrom", start="anchor_start", end="anchor_end",
    )
