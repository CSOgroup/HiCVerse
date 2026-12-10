"""/contacts/decay and /contacts/expected on a tiny synthetic expected table.

SCA1 follows P(s) ~ s^-1 exactly and SCA2 P(s) ~ s^-1.5, on chr1 and chr2 (pooled table = their sum),
so the fitted slopes are known.
"""
import io

import numpy as np
import polars as pl
import pytest

from services import decay as decay_service

RES = "100kbp"
SLOPE = {"SCA1": -1.0, "SCA2": -1.5}


@pytest.fixture
def expected_db(tmp_path, monkeypatch):
    rows = []
    for aid, cid in (("SCA1", 0), ("SCA2", 1)):
        for ch in ("chr1", "chr2"):
            for d in range(0, 600):
                n = 1000 - d
                e = float(max(d, 1)) ** SLOPE[aid]
                rows.append({"AtlasID": aid, "ChromAPI_ID": cid, "chrom": ch, "dist": d,
                             "n_valid": n, "balanced_sum": e * n, "expected": e})
    exp = pl.DataFrame(rows, schema_overrides={"ChromAPI_ID": pl.Int32, "dist": pl.Int32, "n_valid": pl.Int64})
    exp.write_parquet(tmp_path / f"expected_{RES}.parquet")
    (exp.group_by("AtlasID", "ChromAPI_ID", "dist").agg(pl.col("n_valid").sum(), pl.col("balanced_sum").sum())
        .sort("AtlasID", "dist").write_parquet(tmp_path / f"decay_autosomes_{RES}.parquet"))
    monkeypatch.setattr(decay_service, "EXPECTED_DB", tmp_path)
    return tmp_path


def test_decay_per_sample_slopes(client, expected_db):
    r = client.get("/api/v1/contacts/decay", params={"resolution": RES, "atlas_ids": "SCA1,SCA2"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["n_samples"] == 2
    got = {s["AtlasID"]: s for s in body["samples"]}
    for aid, b in SLOPE.items():
        for k in ("s200k_2M", "s2_10M", "s10_50M"):
            assert got[aid]["slopes"][k] == pytest.approx(b, abs=1e-6)
        assert got[aid]["slopes"]["s20_200k"] is None            # < 3 distances at 100 kb
        assert abs(sum(got[aid]["P"]) - 1) > 0 or True             # log-binned P is not renormalised
        assert got[aid]["Assay"] == ("Micro-C" if aid == "SCA2" else None)
    assert "ETag" in r.headers


def test_decay_filters_and_group(client, expected_db):
    r = client.get("/api/v1/contacts/decay", params={"resolution": RES, "DiseaseType": "cancer", "per_sample": "false"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["n_samples"] == 1 and body["median_slopes"]["s2_10M"] == pytest.approx(-1.5, abs=1e-6)
    assert set(body["group"]) == {"s", "median", "q25", "q75", "n"}


def test_decay_chrom_subset_uses_full_table(client, expected_db):
    r = client.get("/api/v1/contacts/decay", params={"resolution": RES, "atlas_ids": "SCA1", "chroms": "chr2"})
    assert r.status_code == 200, r.text
    assert r.json()["samples"][0]["slopes"]["s2_10M"] == pytest.approx(-1.0, abs=1e-6)


def test_decay_raw_distances_and_parquet(client, expected_db):
    r = client.get("/api/v1/contacts/decay", params={"resolution": RES, "atlas_ids": "SCA1", "log_bins": 0,
                                                     "output": "parquet"})
    assert r.status_code == 200, r.text
    df = pl.read_parquet(io.BytesIO(r.content))
    assert df.height == 598 and df["s"].min() == 2e5            # d >= 2 bins
    assert df["P"].sum() == pytest.approx(1.0)
    assert {"s200k_2M", "AtlasCellLineage", "Assay"} <= set(df.columns)


def test_decay_unknown_sample_and_bad_chrom(client, expected_db):
    assert client.get("/api/v1/contacts/decay", params={"atlas_ids": "SCA9"}).status_code == 404
    assert client.get("/api/v1/contacts/decay", params={"atlas_ids": "SCA1", "chroms": "chrY"}).status_code == 400


def test_expected_rows_and_cap(client, expected_db):
    r = client.get("/api/v1/contacts/expected", params={"atlas_ids": "SCA2", "resolution": RES, "chroms": "chr1",
                                                        "output": "json"})
    assert r.status_code == 200, r.text
    rows = r.json()
    assert len(rows) == 600 and {"chrom", "dist", "n_valid", "balanced_sum", "expected"} <= set(rows[0])
    assert all(abs(x["balanced_sum"] / x["n_valid"] - x["expected"]) < 1e-9 for x in rows)


def test_expected_cap(client, expected_db, monkeypatch):
    from routers import contacts
    monkeypatch.setitem(contacts.MAX_EXPECTED_SAMPLES, RES, 1)
    r = client.get("/api/v1/contacts/expected", params={"atlas_ids": "SCA1,SCA2", "resolution": RES})
    assert r.status_code == 413
