"""Tier-1 tests for pure helper functions (no state, no data)."""
import pytest
from fastapi import HTTPException

from services.common import (
    parse_samples,
    parse_allowed_columns,
    get_band_ids_for_distance,
    grouped_parquet_path,
)


def test_parse_samples_from_string_and_iterable():
    assert parse_samples("a, b ,,c") == ["a", "b", "c"]
    assert parse_samples([" x ", "y", ""]) == ["x", "y"]


def test_grouped_parquet_path_local_sharding():
    # chromapi_id // group_size selects the shard; zero-padded to 3 digits.
    assert grouped_parquet_path("/data/50kbp", "chr1", 7, 100).endswith("chr1/group_000.parquet")
    assert grouped_parquet_path("/data/50kbp", "chr1", 150, 100).endswith("chr1/group_001.parquet")


def test_grouped_parquet_path_s3():
    assert grouped_parquet_path("s3://bkt/50kbp", "chr1", 0, 50) == \
        "s3://bkt/50kbp/chr1/group_000.parquet"


def test_band_ids_for_distance():
    assert get_band_ids_for_distance(3) == [0, 1, 2, 3]
    with pytest.raises(HTTPException):
        get_band_ids_for_distance(-1)


def test_parse_allowed_columns():
    assert parse_allowed_columns(None, ["A", "B"], ["A"]) == ["A"]      # default when None
    assert parse_allowed_columns("A,B", ["A", "B"], []) == ["A", "B"]   # valid subset
    with pytest.raises(HTTPException):
        parse_allowed_columns("A,Z", ["A", "B"], [])                    # 'Z' not allowed -> 400
