"""Tier-2 API contract tests (TestClient + the fake-state fixture).

No real data: endpoints are hit against the tiny synthetic state, and heavy
services are monkeypatched to return small DataFrames so we test the *routing +
validation + serialization contract*, not the query engine.
"""
import polars as pl


def test_health(client):
    r = client.get("/api/v1")
    assert r.status_code == 200
    assert r.json()["service"] == "chromAPI"


def test_bad_resolution_is_422(client):
    # `res` is now the shared Resolution Literal path param -> 422, not 400.
    assert client.get("/api/v1/bins/tables/9kbp").status_code == 422


def test_gene_autocomplete_shape(client):
    r = client.get("/api/v1/promoters/gene_names/autocomplete", params={"q": "GENE"})
    assert r.status_code == 200
    body = r.json()
    assert "genes" in body
    assert "GENE1" in body["genes"]


def test_no_samples_matched_is_404(client):
    # A filter that matches nothing in the fake metadata -> 404 (standardized).
    r = client.get("/api/v1/transposable/query_l1intact_profile",
                   params={"uid": "L1_A", "AtlasCellType": "DOES_NOT_EXIST"})
    assert r.status_code == 404


def test_pixel_neighborhood_serializes_200(client, monkeypatch):
    # Regression guard: the endpoint once 500'd because response_model didn't match
    # the payload. Monkeypatch the service to return the real column shape and assert
    # the router serializes it as 200 (not 500).
    import services.pixel_interactions as px
    monkeypatch.setattr(
        px, "query_pixel_neighborhood",
        lambda **kw: pl.DataFrame({
            "AtlasID": ["SCA1"], "anchor_bin_id": [5],
            "BinID1": [5], "BinID2": [7],
            "chrom1": ["chr1"], "start1": [0], "end1": [10],
            "chrom2": ["chr1"], "start2": [50], "end2": [60],
            "dist": [5], "band_id": [5],
            "RawCount": [3.0], "BalancedCount": [1.1], "KR_OE": [0.9],
        }),
    )
    r = client.post("/api/v1/regions/pixels/neighborhood",
                    json={"anchor": {"chrom": "chr1", "start": 0, "end": 10},
                          "samples": ["SCA1"]})
    assert r.status_code == 200
    assert r.json()[0]["KR_OE"] == 0.9
