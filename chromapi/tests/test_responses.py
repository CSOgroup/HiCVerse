"""Encoded table responses (core/responses.py) and their use in /regions/regionSlice."""
import io
import json

import polars as pl
import pyarrow.ipc as ipc
import pyarrow.parquet as pq
import pytest

from core.responses import LEAN_DROP, encode

FRAME = pl.DataFrame({
    "BinID1": [1000, 1000, 1001], "BinID2": [1000, 1010, 1001],
    "chrom1": ["chr1"] * 3, "start1": [10_000_000, 10_000_000, 10_010_000], "end1": [10_010_000, 10_010_000, 10_020_000],
    "chrom2": ["chr1"] * 3, "start2": [10_000_000, 10_100_000, 10_010_000], "end2": [10_010_000, 10_110_000, 10_020_000],
    "dist": [0, 10, 0], "band_id": [0, 1, 0],
    "raw_count": [12, 3, 0], "balanced": [0.5, 0.0123456789, None], "oe": [1.25, 0.987654321, None],
    "AtlasID": ["SCA1", "SCA1", "SCA2"], "AtlasCellLineage": ["blood", "blood", "cervix"],
})


def _decode(payload: bytes, output: str) -> pl.DataFrame:
    if output == "json":
        return pl.DataFrame(json.loads(payload))
    if output == "columnar":
        return pl.DataFrame(json.loads(payload))
    if output == "ndjson":
        return pl.read_ndjson(io.BytesIO(payload))
    if output == "arrow":
        return pl.from_arrow(ipc.open_stream(io.BytesIO(payload)).read_all())
    return pl.from_arrow(pq.read_table(io.BytesIO(payload)))


@pytest.mark.parametrize("output", ["json", "columnar", "ndjson", "arrow", "parquet"])
def test_every_output_round_trips_to_the_same_rows_and_column_order(output):
    back = _decode(encode(FRAME, output), output)
    assert back.columns == FRAME.columns
    assert back.height == FRAME.height
    for c in FRAME.columns:
        a, b = FRAME[c].to_list(), back[c].to_list()
        if FRAME[c].dtype.is_float():
            assert all((x is None and y is None) or abs(x - y) < 1e-12 for x, y in zip(a, b)), c
        else:
            assert a == b, c


def test_json_default_is_the_same_list_of_records_as_before():
    """The web app parses records; the default must not change shape or keys."""
    assert json.loads(encode(FRAME, "json")) == json.loads(json.dumps(FRAME.to_dicts()))


@pytest.mark.parametrize("output", ["json", "arrow", "parquet"])
def test_lean_drops_derivable_columns_and_sends_float32(output):
    back = _decode(encode(FRAME, output, "lean"), output)
    assert not set(LEAN_DROP) & set(back.columns)
    assert {"BinID1", "BinID2", "start1", "start2", "dist", "raw_count", "balanced", "oe", "AtlasID"} <= set(back.columns)
    if output in ("arrow", "parquet"):
        assert back["balanced"].dtype == pl.Float32 and back["oe"].dtype == pl.Float32
    # float32 keeps the stored precision: same value to ~7 significant digits
    assert abs(back["balanced"][1] - 0.0123456789) < 1e-8


def test_binary_outputs_are_much_smaller_than_json_on_a_realistic_frame():
    n = 20_000
    big = pl.concat([FRAME] * (n // FRAME.height))
    j, a = len(encode(big, "json")), len(encode(big, "arrow", "lean"))
    assert a * 5 < j, (j, a)


# ── the endpoint ────────────────────────────────────────────────────────────────
@pytest.fixture
def region_client(client, monkeypatch):
    import routers.regions as regions

    def fake_query(chrom, start, end, samples, resolution, format):
        return FRAME if chrom == "chr1" else pl.DataFrame()
    monkeypatch.setattr(regions, "query_region_contacts", fake_query)
    monkeypatch.setattr(regions, "region_guard", lambda *a, **k: None)

    async def run_direct(guard, fn, *args):
        return fn(*args)
    monkeypatch.setattr(regions, "run_guarded", run_direct)
    return client


BASE = {"chrom": "chr1", "start": 10_000_000, "end": 10_200_000, "samples": "SCA1,SCA2", "resolution": "10kbp"}


def test_region_slice_default_json_unchanged(region_client):
    r = region_client.get("/api/v1/regions/regionSlice", params=BASE)
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("application/json")
    assert r.json() == json.loads(json.dumps(FRAME.to_dicts()))


@pytest.mark.parametrize("output,media", [("columnar", "application/json"), ("ndjson", "application/x-ndjson"),
                                          ("arrow", "application/vnd.apache.arrow.stream"),
                                          ("parquet", "application/vnd.apache.parquet")])
def test_region_slice_outputs(region_client, output, media):
    r = region_client.get("/api/v1/regions/regionSlice", params={**BASE, "output": output, "columns": "lean"})
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith(media)
    back = _decode(r.content, output)
    assert back.height == FRAME.height and "chrom1" not in back.columns
    if output in ("arrow", "parquet"):
        assert "attachment" in r.headers.get("content-disposition", "")


def test_region_slice_empty_is_still_404(region_client):
    r = region_client.get("/api/v1/regions/regionSlice", params={**BASE, "chrom": "chr2"})
    assert r.status_code == 404


def test_region_slice_rejects_unknown_output(region_client):
    assert region_client.get("/api/v1/regions/regionSlice", params={**BASE, "output": "xml"}).status_code == 422


# ── cell caps and readiness ─────────────────────────────────────────────────────
def test_region_slice_too_large_for_json_is_413_with_binary_hint(region_client, monkeypatch):
    import core.responses as resp
    monkeypatch.setattr(resp, "MAX_TEXT_CELLS", 10)
    r = region_client.get("/api/v1/regions/regionSlice", params=BASE)          # 2 samples x 20 bins -> 420 cells
    assert r.status_code == 413 and "output=arrow" in r.json()["detail"]
    r = region_client.get("/api/v1/regions/regionSlice", params={**BASE, "output": "arrow"})
    assert r.status_code == 200                                                # binary budget is larger


def test_pixel_neighborhood_cell_cap(client, monkeypatch):
    import routers.regions as regions
    monkeypatch.setattr(regions, "MAX_NEIGHBORHOOD_CELLS", 100)
    body = {"anchor": {"chrom": "chr1", "start": 10_000_000, "end": 10_000_500}, "samples": ["SCA1", "SCA2"], "resolution": "10kbp", "max_bin_distance": 50}
    r = client.post("/api/v1/regions/pixels/neighborhood", json=body)         # 2 x 101 = 202 cells
    assert r.status_code == 413, r.text


def test_ready_reports_503_without_a_contact_table(client):
    r = client.get("/api/v1/ready")                                           # tests run with no table
    assert r.status_code == 503 and r.json()["status"] == "not ready"
    assert any("contact table" in p or "lookup" in p for p in r.json()["problems"])
