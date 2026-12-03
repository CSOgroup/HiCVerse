"""The contact table: one Delta Lake table, read through Polars.

Layout (built by hicverse_delta_test/12_build_100kb.py and 16_build_by_lineage.py):

    {CONTACTS_DB}/_delta_log/                              versions, per-file min/max stats
    {CONTACTS_DB}/resolution=100kbp/chrom=chr1/lineage=lymphoid/part-*.parquet

    columns  ChromAPI_ID, BinID1, BinID2, dist, raw_count, balanced, oe, grp
             (+ the partition columns resolution, chrom, lineage)

Inside a file, rows are sorted by (grp, dist, BinID1, ChromAPI_ID), where `grp` is the
sample's lineage x cell type x disease block. A cohort query therefore prunes at three
levels, all driven by the filters this module adds:

    lineage IN (...)      -> partition folders (never opened otherwise)
    grp / ChromAPI_ID     -> files and row groups, from their min/max statistics
    dist / BinID ranges   -> row groups (callers add these)

Which lineage and block a sample's rows live in comes from the sample-block lookup written
with the table (CONTACTS_SAMPLES), never from the MasterTable: re-curating a sample's lineage
does not move its rows until the table is migrated, and pruning must follow the rows.

Values are stored under neutral names. The normalisation (ICE in release 2) is recorded in
the table description and exposed as CONTACTS_NORMALIZATION; no code depends on it.
"""
from __future__ import annotations

import logging
import threading
from typing import Iterable

import polars as pl
from deltalake import DeltaTable
from fastapi import HTTPException

import config
from state import state

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_table: DeltaTable | None = None


def table() -> DeltaTable:
    """The contact table, opened once per process at the pinned version (or the latest)."""
    global _table
    if _table is None:
        with _lock:
            if _table is None:
                # config read at call time (not imported by name) so tests can repoint it
                _table = DeltaTable(str(config.CONTACTS_DB), version=config.CONTACTS_VERSION,
                                    storage_options=config.CONTACTS_STORAGE_OPTIONS)
                logger.info("contact table %s opened at version %s", config.CONTACTS_DB, _table.version())
    return _table


def reset() -> None:
    """Forget the opened table (tests, or after repointing CONTACTS_DB)."""
    global _table
    with _lock:
        _table = None


def normalization() -> str:
    """'ICE' / 'KR' / ... as recorded in the table description ('normalization=ICE | ...')."""
    desc = table().metadata().description or ""
    for part in desc.split("|"):
        k, _, v = part.strip().partition("=")
        if k == "normalization":
            return v
    return "unknown"


def blocks_for(chromapi_ids: Iterable[int]) -> tuple[list[int], list[str], list[int]]:
    """ids -> (ids, their lineage partitions, their grp blocks), from the sample-block lookup."""
    ids = sorted({int(i) for i in chromapi_ids})
    missing = [i for i in ids if i not in state.ID_TO_LINEAGE]
    if missing:
        raise HTTPException(500, f"ChromAPI_IDs not in the contact table's sample lookup: {missing[:10]}")
    lineages = sorted({state.ID_TO_LINEAGE[i] for i in ids})
    grps = sorted({state.ID_TO_GRP[i] for i in ids})
    return ids, lineages, grps


def anchor_window(anchor_bins, max_dist: int) -> pl.Expr:
    """Range predicate implied by "BinID1 or BinID2 is an anchor, dist <= max_dist".

    Any such row has BinID1 in [min-D, max] and BinID2 in [min, max+D], so AND-ing this onto the
    is_in() filter selects exactly the same rows. Its value is pruning: the table is sorted by
    (grp, dist, BinID1, ...), and file / row-group statistics can skip on a BinID range but not on
    an OR of is_in() lists (measured ~10 s promoter profiles before this).
    """
    bins = [int(b) for b in anchor_bins]
    if not bins:
        return pl.lit(False)
    lo, hi = min(bins), max(bins)
    return (pl.col("BinID1").is_between(lo - max_dist, hi)
            & pl.col("BinID2").is_between(lo, hi + max_dist))


def scan_contacts(resolution: str, chrom: str, chromapi_ids: Iterable[int] | None = None) -> pl.LazyFrame:
    """Lazy frame over one resolution and chromosome, restricted to the given samples.

    Callers add their own BinID / dist filters and select columns; Polars pushes all of it
    down into the Delta scan. chromapi_ids=None means every sample (one-pixel-across-the-atlas
    style queries)."""
    lf = pl.scan_delta(table()).filter((pl.col("resolution") == resolution) & (pl.col("chrom") == chrom))
    if chromapi_ids is not None:
        ids, lineages, grps = blocks_for(chromapi_ids)
        if not ids:
            raise HTTPException(400, "No samples selected")
        lf = lf.filter(pl.col("lineage").is_in(lineages) & pl.col("grp").is_in(grps)
                       & pl.col("ChromAPI_ID").is_in(ids))
    return lf


def warm_up() -> None:
    """Open the table and touch its smallest partition once, so the first user query does not
    pay for reading the log and file statistics (measured 3.7 s cold vs 0.08 s warm)."""
    try:
        t = table()
        some = next(iter(state.ID_TO_LINEAGE), None)
        if some is not None:
            scan_contacts("100kbp", "chr22", [some]).select(pl.len()).collect()
        logger.info("contact table warm (version %s, normalization %s)", t.version(), normalization())
    except Exception as exc:                       # never fatal: startup checks already ran
        logger.warning("contact table warm-up failed: %s: %s", type(exc).__name__, exc)
