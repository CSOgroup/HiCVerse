from pathlib import Path
from typing import Iterable

from fastapi import HTTPException

from state import state


def join_uri(root: str | Path, *parts: str) -> str:
    return "/".join(
        [str(root).rstrip("/")]
        + [str(part).strip("/") for part in parts]
    )


def ensure_metadata_loaded() -> None:
    if (
        state.M_main is None
        or not state.BIN_TABLES
        or not state.PROM_LOOKUP
        or not state.PROM_TO_CHROM
        or not state.SAMPLE_TO_ID
    ):
        state.load()


def ensure_state_loaded() -> None:
    if state.M_main is None or not state.BIN_TABLES:
        state.load()


def parse_samples(samples: str | Iterable[str]) -> list[str]:
    if isinstance(samples, str):
        return [s.strip() for s in samples.split(",") if s.strip()]

    return [str(s).strip() for s in samples if str(s).strip()]


def parse_allowed_columns(
    values: str | Iterable[str] | None,
    *,
    allowed: Iterable[str],
    default: list[str] | None = None,
    field_name: str = "columns",
) -> list[str]:
    if values is None:
        return list(default or [])

    if isinstance(values, str):
        cols = [v.strip() for v in values.split(",") if v.strip()]
    else:
        cols = [str(v).strip() for v in values if str(v).strip()]

    invalid = sorted(set(cols) - set(allowed))

    if invalid:
        raise HTTPException(
            400,
            f"Unsupported {field_name}: {', '.join(invalid)}. "
            f"Allowed: {', '.join(sorted(allowed))}",
        )

    return cols


def get_band_ids_for_distance(max_bin_distance: int) -> list[int]:
    if max_bin_distance < 0:
        raise HTTPException(
            400,
            "max_bin_distance must be >= 0",
        )

    return list(range(max_bin_distance + 1))


def grouped_parquet_path(
    root: str,
    partition: str,
    item_id: int,
    *,
    group_size: int,
    prefix: str = "group",
    digits: int = 3,
) -> str:
    group_num = item_id // group_size

    return join_uri(
        root,
        partition,
        f"{prefix}_{group_num:0{digits}d}.parquet",
    )
# """
# Helper functions for the query engine.

# Loads lookup tables and defines common functions for querying cis Hi-C data, such as parsing samples, determining group paths, and calculating band IDs based on distance. This module is used by the high_res_query service to efficiently retrieve promoter contact data from pre-processed Parquet files.

# """
# import json
# from pathlib import Path
# import asyncio

# from config import MAX_REGION_SIZE, META_MASTER

# import polars as pl
# from typing import Literal, Iterable
# from state import state

# MAX_CONCURRENT_SCANS = 20  # ~cores on your machine

# def join_uri(root: str | Path, *parts: str) -> str:
#     return "/".join(
#         [str(root).rstrip("/")]
#         + [part.strip("/") for part in parts]
#     )

# def ensure_metadata_loaded():
#     if (
#         state.M_main is None
#         or not state.BIN_TABLES
#         or not state.PROM_LOOKUP
#         or not state.PROM_TO_CHROM
#         or not state.SAMPLE_TO_ID
#     ):
#         state.load()

# def ensure_state_loaded() -> None:
#     if state.M_main is None or not state.BIN_TABLES:
#         state.load()

# def parse_samples(samples: str | Iterable[str]) -> list[str]:
#     if isinstance(samples, str):
#         return [s.strip() for s in samples.split(",") if s.strip()]
#     return [str(s).strip() for s in samples if str(s).strip()]

# def get_band_ids_for_distance(max_bin_distance: int) -> list[int]:
#     if max_bin_distance < 0:
#         raise HTTPException(400, "max_bin_distance must be >= 0")
#     return list(range(max_bin_distance + 1))

# def group_num_from_id(
#     item_id: int,
#     *,
#     group_size: int,
# ) -> int:
#     return item_id // group_size

# def grouped_parquet_path(
#     root: str,
#     partition: str,
#     item_id: int,
#     *,
#     group_size: int,
#     prefix: str = "group",
#     digits: int = 3,
# ) -> str:
#     group_num = item_id // group_size

#     return join_uri(
#         root,
#         partition,
#         f"{prefix}_{group_num:0{digits}d}.parquet",
#     )
