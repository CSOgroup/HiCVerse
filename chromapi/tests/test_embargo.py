"""Download embargo (core/embargo.py): gated routes answer 403 with a JSON notice; queries stay open.

The flags are read from the config module at request time, so monkeypatching
config.DOWNLOADS_EMBARGO / config.EXPORTS_EMBARGO flips them without reloading the app.
With the flags off, the gated routes must behave exactly as before — here that means
anything but the embargo 403 (S3 is not configured in tests, so file routes answer 503/400).
"""
import pytest

import config

GATED_DOWNLOADS = [
    ("get", "/api/v1/files/SCA1/mcool"),
    ("get", "/api/v1/files/SCA1/subcomp"),
    ("get", "/api/v1/files/manifest?samples=SCA1"),
    ("get", "/api/v1/compartments/chrom?chrom=chr1&resolution=50kbp&format=csv"),
]
GATED_EXPORTS = [
    ("post", "/api/v1/exports/chromosome"),
    ("get", "/api/v1/exports/abcdef123456/download"),
    ("post", "/api/v1/exports/pixels/region"),
    ("get", "/api/v1/exports/pixels/00000000-0000-0000-0000-000000000000/download"),
]
CHROM_EXPORT_BODY = {"resolution": "100kbp", "chrom": "chr1", "atlas_ids": ["SCA1"]}
REGION_BODY = {"atlas_ids": ["SCA1"], "chrom": "chr1", "start": 0, "end": 1_000_000, "resolution": "10kbp"}


def _call(client, method, url, reject_before_queue=False):
    """reject_before_queue: send a body the route refuses with a 4xx before it would queue a
    Celery task (there is no broker in tests) — used where the embargo must NOT apply."""
    if method == "post":
        body = dict(CHROM_EXPORT_BODY if url.endswith("/chromosome") else REGION_BODY)
        if reject_before_queue:
            body["atlas_ids"] = []
        return client.post(url, json=body)
    return client.get(url, follow_redirects=False)


def _is_embargo(res):
    return res.status_code == 403 and res.json().get("embargo") is True


@pytest.fixture
def downloads_embargo(monkeypatch):
    monkeypatch.setattr(config, "DOWNLOADS_EMBARGO", True)
    monkeypatch.setattr(config, "SITE_CONTACT", "contact@example.org")


@pytest.fixture
def exports_embargo(monkeypatch):
    monkeypatch.setattr(config, "EXPORTS_EMBARGO", True)


@pytest.mark.parametrize("method,url", GATED_DOWNLOADS)
def test_downloads_gated_when_on(client, downloads_embargo, method, url):
    res = _call(client, method, url)
    assert _is_embargo(res), (url, res.status_code, res.text[:200])
    body = res.json()
    assert "publication" in body["detail"]
    assert body["contact"] == "contact@example.org"
    assert res.headers.get("cache-control") == "no-store"


@pytest.mark.parametrize("method,url", GATED_DOWNLOADS)
def test_downloads_unchanged_when_off(client, monkeypatch, method, url):
    monkeypatch.setattr(config, "DOWNLOADS_EMBARGO", False)
    res = _call(client, method, url)
    assert not _is_embargo(res), (url, res.status_code)


@pytest.mark.parametrize("method,url", GATED_EXPORTS)
def test_exports_gated_when_on(client, exports_embargo, method, url):
    res = _call(client, method, url)
    assert _is_embargo(res), (url, res.status_code, res.text[:200])


@pytest.mark.parametrize("method,url", GATED_EXPORTS)
def test_exports_not_gated_by_downloads_flag(client, downloads_embargo, monkeypatch, method, url):
    """DOWNLOADS_EMBARGO alone leaves the capped export jobs open (EXPORTS_EMBARGO is separate)."""
    monkeypatch.setattr(config, "EXPORTS_EMBARGO", False)
    res = _call(client, method, url, reject_before_queue=True)
    assert res.status_code != 500, (url, res.status_code)
    assert not _is_embargo(res), (url, res.status_code)


def test_queries_stay_open_under_both_embargoes(client, downloads_embargo, exports_embargo):
    for url in ("/api/v1", "/api/v1/metadata", "/api/v1/metadata/fetch_meta",
                "/api/v1/exports/limits", "/api/v1/files/attributes"):
        res = client.get(url)
        assert not _is_embargo(res), (url, res.status_code)
    assert client.get("/api/v1/metadata").status_code == 200


def test_site_config_reports_flags(client, monkeypatch):
    monkeypatch.setattr(config, "DOWNLOADS_EMBARGO", False)
    monkeypatch.setattr(config, "EXPORTS_EMBARGO", False)
    off = client.get("/api/v1/site/config").json()
    assert off["downloads_embargo"] is False and off["exports_embargo"] is False and off["embargo_notice"] == ""
    monkeypatch.setattr(config, "DOWNLOADS_EMBARGO", True)
    on = client.get("/api/v1/site/config")
    assert on.status_code == 200 and on.headers.get("etag")
    body = on.json()
    assert body["downloads_embargo"] is True and "publication" in body["embargo_notice"]


# ── the companion paper's compartment clusters are withheld under the download embargo ──

@pytest.fixture
def client_with_clusters(client):
    import polars as pl
    from state import state
    state.M_main = state.M_main.with_columns(pl.Series("clusters", [3, 7]))
    return client


@pytest.mark.parametrize("url", ["/api/v1/metadata", "/api/v1/metadata/fetch_meta", "/api/v1/metadata/filter"])
def test_clusters_served_when_off_and_dropped_when_on(client_with_clusters, monkeypatch, url):
    monkeypatch.setattr(config, "DOWNLOADS_EMBARGO", False)
    off = client_with_clusters.get(url)
    assert off.status_code == 200 and all("clusters" in r for r in off.json())
    monkeypatch.setattr(config, "DOWNLOADS_EMBARGO", True)
    on = client_with_clusters.get(url)
    assert on.status_code == 200 and on.json() and all("clusters" not in r for r in on.json())
    assert all("AtlasID" in r for r in on.json())      # everything else is still served


def test_metadata_etag_differs_by_flag(client_with_clusters, monkeypatch):
    monkeypatch.setattr(config, "DOWNLOADS_EMBARGO", False)
    e_off = client_with_clusters.get("/api/v1/metadata").headers["etag"]
    monkeypatch.setattr(config, "DOWNLOADS_EMBARGO", True)
    r_on = client_with_clusters.get("/api/v1/metadata", headers={"If-None-Match": e_off})
    assert r_on.status_code == 200, "a cached embargo-off payload must not be revalidated under the embargo"
    assert r_on.headers["etag"] != e_off
