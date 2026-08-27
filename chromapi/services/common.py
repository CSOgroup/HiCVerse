import random
import re
from pathlib import Path
from typing import Any, Iterable

import polars as pl
from fastapi import HTTPException

from state import state

MAX_GROUP_SAMPLES = 600


def filter_group_samples(
    AtlasCellLineage: str | None = None,
    AtlasCellType: str | None = None,
    AtlasOrgan: str | None = None,
    DiseaseType: str | None = None,
    CancerType: str | None = None,
    AtlasSampleType: str | None = None,
    min_cis_contacts: float | None = None,
    max_samples: int | None = MAX_GROUP_SAMPLES,
) -> list[str]:
    """Return AtlasIDs matching the given metadata filters.

    Single source of truth for metadata → AtlasID filtering across all routers.

    `max_samples` caps the result via a random down-sample (the region/compartment
    "group" endpoints pass the default MAX_GROUP_SAMPLES). Callers that rely on their
    own downstream caps (promoter / transposable, bounded by MAX_PIXEL_QUERY_SIZE /
    MAX_HEATMAP_SAMPLES) pass ``max_samples=None`` to get the full matched set.

    `min_cis_contacts` drops samples whose total cis contact count falls below the
    threshold — a sequencing-depth floor, so a shallow sample does not carry the same
    weight in a group aggregate as a deep one. It is applied *before* the down-sample
    on purpose: filtering afterwards would be filtering a random subset that had
    already been chosen, so the threshold could not influence which samples survive,
    which is the entire point of setting one.

    Note that `state.load()` fills nulls in float columns with 0, so a sample with no
    recorded depth reads as 0 and is excluded by any positive threshold. That is the
    intended reading — unknown depth is not evidence of sufficient depth — but it does
    mean a threshold of 0 and no threshold at all are not the same query.
    """
    if state.M_main is None:
        raise HTTPException(500, "Metadata is not loaded")

    df = state.M_main

    if AtlasSampleType:
        df = df.filter(pl.col("AtlasSampleType") == AtlasSampleType)
    if AtlasCellLineage:
        df = df.filter(pl.col("AtlasCellLineage") == AtlasCellLineage)
    if AtlasCellType:
        df = df.filter(pl.col("AtlasCellType") == AtlasCellType)
    if DiseaseType:
        df = df.filter(pl.col("DiseaseType") == DiseaseType)
    if CancerType:
        df = df.filter(pl.col("CancerType") == CancerType)
    if AtlasOrgan and "AtlasOrgan" in df.columns:
        df = df.filter(pl.col("AtlasOrgan") == AtlasOrgan)

    if min_cis_contacts is not None and min_cis_contacts > 0:
        if "total_cis_contacts" not in df.columns:
            raise HTTPException(
                500,
                "Metadata does not contain total_cis_contacts, so a cis-depth "
                "threshold cannot be applied",
            )
        df = df.filter(pl.col("total_cis_contacts") >= min_cis_contacts)

    if "AtlasID" not in df.columns:
        raise HTTPException(500, "Metadata does not contain AtlasID")

    samples = df["AtlasID"].drop_nulls().unique().to_list()
    if max_samples is not None and len(samples) > max_samples:
        samples = random.sample(samples, max_samples)
    return samples


def ensure_state_loaded() -> None:
    if state.M_main is None or not state.BIN_TABLES:
        state.load()


def ensure_metadata_loaded() -> None:
    if state.M_main is None or not state.BIN_TABLES or not state.SAMPLE_TO_ID:
        state.load()


def join_uri(base: Any, *parts: str) -> Any:
    """Join URI or path components for both S3 and local paths."""
    base_str = str(base)
    if base_str.startswith("s3://"):
        if not parts:
            return base_str
        return base_str.rstrip("/") + "/" + "/".join(str(p).strip("/") for p in parts)
    result = Path(base)
    for p in parts:
        result = result / str(p)
    return result


def parse_samples(samples: str | Iterable[str]) -> list[str]:
    if isinstance(samples, str):
        return [s.strip() for s in samples.split(",") if s.strip()]
    return [str(s).strip() for s in samples if str(s).strip()]


def parse_allowed_columns(
    values: str | Iterable[str] | None,
    allowed: Iterable[str],
    default: list[str],
    field_name: str = "columns",
) -> list[str]:
    if values is None:
        return list(default)
    if isinstance(values, str):
        cols = [v.strip() for v in values.split(",") if v.strip()]
    else:
        cols = [str(v).strip() for v in values if str(v).strip()]
    allowed_set = set(allowed)
    invalid = sorted(set(cols) - allowed_set)
    if invalid:
        raise HTTPException(
            400,
            f"Unsupported {field_name}: {', '.join(invalid)}. "
            f"Allowed: {', '.join(sorted(allowed_set))}",
        )
    return cols


def get_band_ids_for_distance(max_bin_distance: int) -> list[int]:
    if max_bin_distance < 0:
        raise HTTPException(400, "max_bin_distance must be >= 0")
    return list(range(max_bin_distance + 1))


# Chromosome names are interpolated into filesystem paths ({SUB_PQ}/{res}/{chrom}.parquet,
# {PQ_DB}/{res}/{chrom}/group_NNN.parquet), so anything that is not a plain chromosome name
# is a path-traversal primitive. Most callers happen to resolve `chrom` against the in-memory
# bin table first and bail out before touching a path, but that is an accident of call order,
# not a guarantee — /compartments passed the raw query value straight through, which made
# `chrom=../../jobs/<id>/pixels` read an arbitrary parquet and return its whole contents.
#
# A regex rather than a bin-table lookup on purpose: it is stateless (usable from the worker
# and from services that run before state.load()), it cannot be weakened by a bin table that
# happens to contain an odd name, and it rejects the two characters that matter — `/` and `.`.
# The `chr` prefix matches how the files are actually named on disk (available_subcomp_samples
# globs `chr*.parquet`).
CHROM_RE = re.compile(r"^chr[0-9A-Za-z]{1,5}$")


def validate_chrom(chrom: str) -> str:
    """Return `chrom` unchanged, or raise 400 if it is not a plain chromosome name.

    Call this before any path is built from a caller-supplied chromosome.
    """
    if not isinstance(chrom, str) or not CHROM_RE.fullmatch(chrom):
        raise HTTPException(400, f"Invalid chromosome name: {chrom!r}")
    return chrom


def grouped_parquet_path(
    base: Any,
    chrom: str,
    chromapi_id: int,
    group_size: int,
) -> str:
    group_num = chromapi_id // group_size
    base_str = str(base)
    if base_str.startswith("s3://"):
        return f"{base_str.rstrip('/')}/{chrom}/group_{group_num:03d}.parquet"
    return str(Path(base) / chrom / f"group_{group_num:03d}.parquet")
