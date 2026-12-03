"""services/contacts.py against a real (tiny) Delta table: the filters it adds must select
exactly the requested samples, via their lineage partition and block, and nothing else."""
import polars as pl
import pytest
from deltalake import write_deltalake
from fastapi import HTTPException

import config
from services import contacts
from state import state


@pytest.fixture
def table(tmp_path, monkeypatch):
    # 4 samples: 10, 11 in lineage a (blocks 1, 2), 20 in lineage b (block 3), 30 in lineage c.
    rows = [(10, "a", 1), (11, "a", 2), (20, "b", 3), (30, "c", 4)]
    df = pl.DataFrame({
        "ChromAPI_ID": pl.Series([r[0] for r in rows for _ in range(3)], dtype=pl.Int32),
        "BinID1": pl.Series([0, 1, 2] * len(rows), dtype=pl.Int32),
        "BinID2": pl.Series([1, 2, 3] * len(rows), dtype=pl.Int32),
        "dist": pl.Series([1, 1, 1] * len(rows), dtype=pl.Int32),
        "raw_count": pl.Series([1.0, 2.0, 3.0] * len(rows), dtype=pl.Float32),
        "balanced": pl.Series([0.1, 0.2, 0.3] * len(rows), dtype=pl.Float32),
        "oe": pl.Series([1.5, 1.0, 0.5] * len(rows), dtype=pl.Float32),
        "grp": pl.Series([r[2] for r in rows for _ in range(3)], dtype=pl.Int16),
        "resolution": ["100kbp"] * 12, "chrom": ["chr22"] * 12,
        "lineage": [r[1] for r in rows for _ in range(3)],
    })
    path = tmp_path / "pq_db_ice"
    write_deltalake(str(path), df.to_arrow(), partition_by=["resolution", "chrom", "lineage"])
    monkeypatch.setattr(config, "CONTACTS_DB", path)
    monkeypatch.setattr(config, "CONTACTS_STORAGE_OPTIONS", None)
    monkeypatch.setattr(state, "ID_TO_LINEAGE", {r[0]: r[1] for r in rows})
    monkeypatch.setattr(state, "ID_TO_GRP", {r[0]: r[2] for r in rows})
    contacts.reset()
    yield path
    contacts.reset()


def test_scan_returns_only_the_requested_samples(table):
    out = contacts.scan_contacts("100kbp", "chr22", [11, 20]).collect()
    assert sorted(out["ChromAPI_ID"].unique().to_list()) == [11, 20]
    assert out.height == 6


def test_blocks_for_derives_partitions_and_blocks(table):
    ids, lineages, grps = contacts.blocks_for([20, 10, 10])
    assert ids == [10, 20] and lineages == ["a", "b"] and grps == [1, 3]


def test_scan_without_ids_reads_every_sample(table):
    out = contacts.scan_contacts("100kbp", "chr22").select(pl.col("ChromAPI_ID").n_unique()).collect().item()
    assert out == 4


def test_other_resolution_or_chromosome_is_empty(table):
    assert contacts.scan_contacts("10kbp", "chr22", [10]).collect().height == 0
    assert contacts.scan_contacts("100kbp", "chr1", [10]).collect().height == 0


def test_unknown_id_is_an_error_not_an_empty_result(table):
    with pytest.raises(HTTPException) as e:
        contacts.scan_contacts("100kbp", "chr22", [10, 99])
    assert "99" in str(e.value.detail)


def test_values_come_back_under_neutral_names(table):
    cols = contacts.scan_contacts("100kbp", "chr22", [10]).collect_schema().names()
    assert {"raw_count", "balanced", "oe"} <= set(cols)
    assert not {"RawCount", "BalancedCount", "KR_OE"} & set(cols)
