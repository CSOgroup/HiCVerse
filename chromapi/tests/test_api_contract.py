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
    # Valid values whose combination matches nothing in the fake metadata -> 404 (standardized).
    r = client.get("/api/v1/transposable/query_l1intact_profile",
                   params={"uid": "L1_A", "AtlasCellType": "HeLa", "DiseaseType": "healthy"})
    assert r.status_code == 404


def test_unknown_filter_value_is_400(client):
    # A value the column never takes is a typo, not "no data": 400 listing the valid values.
    r = client.get("/api/v1/transposable/query_l1intact_profile",
                   params={"uid": "L1_A", "AtlasCellType": "DOES_NOT_EXIST"})
    assert r.status_code == 400
    assert "Valid values" in r.json()["detail"]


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
            "raw_count": [3.0], "balanced": [1.1], "oe": [0.9],
        }),
    )
    r = client.post("/api/v1/regions/pixels/neighborhood",
                    json={"anchor": {"chrom": "chr1", "start": 0, "end": 10},
                          "samples": ["SCA1"]})
    assert r.status_code == 200
    assert r.json()[0]["oe"] == 0.9


def test_bins_chromosomes_lists_the_query_set(client):
    from config import EXCLUDED_CHROMOSOMES, QUERY_CHROMOSOMES
    r = client.get("/api/v1/bins/chromosomes")
    assert r.status_code == 200
    body = r.json()
    assert body["chromosomes"] == list(QUERY_CHROMOSOMES)
    assert body["excluded"] == list(EXCLUDED_CHROMOSOMES)


def test_chry_is_a_400_on_compartments_not_an_empty_200(client):
    """Regression: /compartments/rank_profile?chrom=chrY returned 200 with data=[]."""
    r = client.get("/api/v1/compartments/rank_profile", params={"chrom": "chrY", "resolution": "50kbp"})
    assert r.status_code == 400
    assert "chrY" in r.json()["detail"]


def test_chry_is_a_400_on_bin_annotations(client):
    r = client.get("/api/v1/bins/annotations/100kbp/promoters",
                   params={"chrom": "chrY", "start": 0, "end": 1_000_000})
    assert r.status_code == 400
    assert "chrY" in r.json()["detail"]


def test_docs_pages_load_assets_from_an_origin_the_csp_allows(client):
    """Regression: FastAPI's default pages fetch Swagger UI / ReDoc from cdn.jsdelivr.net,
    which traefik/dynamic/headers.yml's CSP does not list — /api/docs rendered blank in
    production. The pages must reference unpkg.com (allowed) and nothing else external."""
    import re
    for path in ("/api/docs", "/api/redoc"):
        r = client.get(path)
        assert r.status_code == 200, path
        origins = set(re.findall(r'https?://([^/"\']+)', r.text))
        assert "unpkg.com" in origins, path
        assert "cdn.jsdelivr.net" not in origins, path
        assert origins <= {"unpkg.com"}, (path, origins)
    assert client.get("/api/openapi.json").status_code == 200


def test_openapi_hides_the_unreleased_surface_but_the_routes_still_serve(client):
    """The public schema is curated in main.py (DOCS_HIDDEN_TAGS / DOCS_HIDDEN_PATHS).
    Hidden must mean hidden from the docs only — the frontend calls several of these."""
    import main
    schema = client.get("/api/openapi.json").json()
    paths = schema["paths"]
    tags_used = {t for ops in paths.values() for o in ops.values() for t in o.get("tags", [])}
    assert not (tags_used & main.DOCS_HIDDEN_TAGS), tags_used & main.DOCS_HIDDEN_TAGS
    assert not (set(paths) & main.DOCS_HIDDEN_PATHS), set(paths) & main.DOCS_HIDDEN_PATHS
    assert {t["name"] for t in schema["tags"]}.isdisjoint(main.DOCS_HIDDEN_TAGS)
    # the public core is still documented
    for p in ("/api/v1/metadata", "/api/v1/regions/regionSlice", "/api/v1/compartments/rank_profile",
              "/api/v1/exports/chromosome", "/api/v1/files/{atlas_id}/mcool", "/api/v1/bins/chromosomes"):
        assert p in paths, p
    # and a hidden route still answers (autocomplete needs no state beyond the fixture)
    r = client.get("/api/v1/transposable/l1_ids/autocomplete", params={"q": "L1"})
    assert r.status_code == 200
    assert client.get("/api/v1/updates").status_code == 200
