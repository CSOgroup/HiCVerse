"""Subcompartment embargo: the Calder calls are release-2 analysis output.

They are served two ways — raw per-sample .bed.gz from cold/v2/subcomp/, and the same
calls as parquet behind /compartments — so closing one plane alone achieves nothing.
Three controls, and they do not all activate the same way:

  * /files/{id}/subcomp and /compartments/region require a key, which is inert until
    EXPORT_API_KEYS is set (the gate fails open to "anonymous" by design, so the feature
    can ship before keys are provisioned).
  * The cohort floor on the aggregate endpoints is UNCONDITIONAL — it protects whether
    or not keys exist, because a mean over one sample is that sample.
"""
import pytest

import main
from config import MIN_AGGREGATE_SAMPLES
from routers.compartments import _require_cohort
from fastapi import HTTPException


# --- the cohort floor: unconditional, so test it directly -------------------------

def test_a_cohort_below_the_floor_is_refused():
    with pytest.raises(HTTPException) as exc:
        _require_cohort(1)
    assert exc.value.status_code == 400
    assert "too small to aggregate" in exc.value.detail
    assert str(MIN_AGGREGATE_SAMPLES) in exc.value.detail


def test_the_refusal_says_which_group_so_compare_rank_is_diagnosable():
    with pytest.raises(HTTPException) as exc:
        _require_cohort(2, "Group B")
    assert exc.value.detail.startswith("Group B")


@pytest.mark.parametrize("n", [MIN_AGGREGATE_SAMPLES, MIN_AGGREGATE_SAMPLES + 1, 600])
def test_a_cohort_at_or_above_the_floor_is_allowed(n):
    assert _require_cohort(n) is None


def test_the_floor_is_at_least_two_so_an_aggregate_is_never_one_sample():
    """A floor of 1 would make the whole control meaningless."""
    assert MIN_AGGREGATE_SAMPLES >= 2


# --- both planes are gated, not just the files -----------------------------------

@pytest.fixture
def gated(monkeypatch):
    """Populate the key registry so the gates actually enforce.

    EXPORT_API_KEYS is parsed into _REGISTRY at import time, and an empty registry makes
    every gate return "anonymous" — by design, so the feature can ship before keys are
    provisioned. These tests are about what happens once it is set.
    """
    import core.security as security
    monkeypatch.setattr(security, "_REGISTRY", {"k-embargo": "tester"})
    return {"X-API-Key": "k-embargo"}


# --- both planes closed, not just the files ---------------------------------------
# Tested through the client rather than by walking app.routes: included routers are
# nested behind _IncludedRouter in this FastAPI version, and asserting on framework
# internals would break on upgrade. What matters is the status code a caller sees.

EMBARGOED = [
    "/api/v1/files/SCA1/subcomp",                                     # raw .bed.gz
    "/api/v1/compartments/region?chrom=chr1&start=0&end=100000&samples=SCA1",  # parquet twin
    "/api/v1/compartments/chrom?chrom=chr1&samples=SCA1",             # whole-chromosome
]


@pytest.mark.parametrize("url", EMBARGOED)
def test_per_sample_subcompartment_access_needs_a_key(client, gated, url):
    assert client.get(url).status_code == 401


@pytest.mark.parametrize("url", EMBARGOED)
def test_a_key_holder_gets_past_the_gate(client, gated, url):
    """Not asserting 200 — the fixture has no real parquet. Anything but 401 means the
    gate let the caller through, which is the point: the data is embargoed, not deleted."""
    assert client.get(url, headers=gated).status_code != 401


@pytest.mark.parametrize("url", EMBARGOED)
def test_the_web_ui_is_unaffected(client, gated, url):
    """Same-origin requests resolve to "web-ui" and need no key, so the IGV
    subcompartment track and the Collection page keep working."""
    assert client.get(url, headers={"Referer": "http://testserver/igv-view"}).status_code != 401


def test_cohort_summaries_stay_open(client, gated):
    """The embargo is on per-sample data. Aggregates are what the visualisation page
    runs on, and the cohort floor protects them instead of a key."""
    r = client.get("/api/v1/compartments/rank_profile",
                   params={"chrom": "chr1", "resolution": "50kbp"})
    assert r.status_code != 401


# --- and it is not advertised ----------------------------------------------------

def test_the_embargoed_file_route_is_hidden_from_the_public_docs(client):
    assert "/api/v1/files/{atlas_id}/subcomp" in main.DOCS_HIDDEN_PATHS
    assert "/api/v1/files/{atlas_id}/subcomp" not in client.get("/api/openapi.json").json()["paths"]


def test_the_mcool_route_is_still_documented(client):
    """Only subcompartments are embargoed here — mcools are a reprocessing of public
    repository data and stay available."""
    assert "/api/v1/files/{atlas_id}/mcool" in client.get("/api/openapi.json").json()["paths"]
