from pathlib import Path
from typing import Any, Iterable

from fastapi import HTTPException

from state import state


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
