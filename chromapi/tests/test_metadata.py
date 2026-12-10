"""Contract tests for /api/v1/metadata.

These three endpoints are the most-requested in the app — every page load reads
the master table — and until now none of them had cover. They are also fully
exercisable from the synthetic `state.M_main` in conftest, with no parquet or CSV
on disk, which is why they come first.

CI runs pytest with CACHE_ENABLED=false (.github/workflows/ci-chromapi.yml), so these
exercise the cache-disabled path: `cached_json` must be transparent when Redis is
out of the picture. That is the fail-open guarantee core/cache.py promises.
"""


def test_list_maps_returns_all_rows(client):
    res = client.get("/api/v1/metadata")
    assert res.status_code == 200
    body = res.json()
    assert isinstance(body, list)
    assert {row["AtlasID"] for row in body} == {"SCA1", "SCA2"}


def test_fetch_meta_matches_list_maps(client):
    """Both endpoints are backed by the same service function; keep them in step."""
    assert client.get("/api/v1/metadata").json() == client.get(
        "/api/v1/metadata/fetch_meta"
    ).json()


def test_filter_narrows_result(client):
    res = client.get("/api/v1/metadata/filter", params={"tissue": "blood"})
    assert res.status_code == 200
    body = res.json()
    assert [row["AtlasID"] for row in body] == ["SCA1"]


def test_filter_is_case_insensitive(client):
    """The endpoint documents case-insensitive matching.

    It was case-*sensitive*: str.contains(literal=True) does not fold case, so
    ?tissue=Blood returned nothing against a "blood" column.
    """
    lower = client.get("/api/v1/metadata/filter", params={"tissue": "blood"}).json()
    upper = client.get("/api/v1/metadata/filter", params={"tissue": "BLOOD"}).json()
    mixed = client.get("/api/v1/metadata/filter", params={"tissue": "BlOoD"}).json()
    assert lower == upper == mixed
    assert len(lower) == 1


def test_filter_is_substring_not_exact(client):
    res = client.get("/api/v1/metadata/filter", params={"cell_type": "M12"})
    assert [row["AtlasID"] for row in res.json()] == ["SCA1"]


def test_filter_combines_fields_conjunctively(client):
    """Two filters that match different samples must yield nothing, not either one."""
    res = client.get(
        "/api/v1/metadata/filter",
        params={"tissue": "blood", "disease": "cancer"},
    )
    assert res.status_code == 200
    assert res.json() == []


def test_filter_on_assay_skips_null_cells(client):
    """Assay is a real column the endpoint filters on, and SCA1's value is null.

    Two things at once: the column exists at all (it was missing from the fixture,
    so any /filter?assay= request raised ColumnNotFound), and a null cell is falsy
    rather than an error — that is what str.contains(strict=False) buys.
    """
    res = client.get("/api/v1/metadata/filter", params={"assay": "micro-c"})
    assert res.status_code == 200
    assert [row["AtlasID"] for row in res.json()] == ["SCA2"]


def test_filter_unknown_value_returns_empty_not_error(client):
    res = client.get("/api/v1/metadata/filter", params={"tissue": "no-such-tissue"})
    assert res.status_code == 200
    assert res.json() == []


def test_filter_without_params_returns_everything(client):
    assert len(client.get("/api/v1/metadata/filter").json()) == 2


def test_filter_on_disease(client):
    res = client.get("/api/v1/metadata/filter", params={"disease": "healthy"})
    assert res.status_code == 200
    assert [row["AtlasID"] for row in res.json()] == ["SCA1"]


def test_list_maps_is_browser_cacheable(client):
    """The table is ~1.35 MB and was re-downloaded on every page load: it now carries a
    validator and a short max-age, and a matching If-None-Match gets an empty 304."""
    first = client.get("/api/v1/metadata")
    etag = first.headers.get("etag")
    assert etag and first.headers.get("cache-control") == "public, max-age=300"
    again = client.get("/api/v1/metadata", headers={"If-None-Match": etag})
    assert again.status_code == 304 and again.content == b""
    assert again.headers.get("etag") == etag
    other = client.get("/api/v1/metadata", headers={"If-None-Match": '"stale"'})
    assert other.status_code == 200 and other.json() == first.json()


def test_fetch_meta_is_browser_cacheable(client):
    res = client.get("/api/v1/metadata/fetch_meta")
    assert res.headers.get("etag") and "max-age" in res.headers.get("cache-control", "")
