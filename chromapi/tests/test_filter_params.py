"""Metadata filters: column names, compatibility aliases, strict parameters and values.

The trap this guards against: /metadata/filter accepted only short names and FastAPI
dropped anything else, so `?AtlasCellLineage=Lymphoid` returned the whole atlas — and a
script then exported every map. Now the endpoint speaks the same column names as every
other cohort endpoint, unknown parameters are a 400 on all cohort routers, and an unknown
value for a known field is a 400 that lists the valid values.
"""
import pytest

F = "/api/v1/metadata/filter"


def ids(res):
    assert res.status_code == 200, res.text
    return sorted(r["AtlasID"] for r in res.json())


# ── column names (exact) ─────────────────────────────────────────────────────────
@pytest.mark.parametrize("params, expected", [
    ({"AtlasCellLineage": "blood"}, ["SCA1"]),          # the lineage filter that did not exist
    ({"AtlasCellType": "HeLa"}, ["SCA2"]),
    ({"AtlasTissue": "cervix"}, ["SCA2"]),
    ({"DiseaseType": "healthy"}, ["SCA1"]),
    ({"CancerType": "carcinoma"}, ["SCA2"]),
    ({"AtlasSampleType": "cell line"}, ["SCA1", "SCA2"]),
    ({"Assay": "Micro-C"}, ["SCA2"]),
    ({"AtlasCellLineage": "blood", "DiseaseType": "healthy"}, ["SCA1"]),
    ({"AtlasCellLineage": "blood", "DiseaseType": "cancer"}, []),   # both valid, no overlap: empty, not 400
])
def test_column_name_filters(client, params, expected):
    assert ids(client.get(F, params=params)) == expected


def test_lineage_filter_is_not_ignored(client):
    """The production trap: a lineage filter must narrow the result, never return everything."""
    every = ids(client.get(F))
    assert ids(client.get(F, params={"AtlasCellLineage": "blood"})) != every


def test_min_cis_contacts(client):
    import polars as pl
    from state import state
    state.M_main = state.M_main.with_columns(pl.Series("total_cis_contacts", [2e8, 5e7]))
    assert ids(client.get(F, params={"min_cis_contacts": 1e8})) == ["SCA1"]


# ── compatibility aliases (substring, case-insensitive) ──────────────────────────
@pytest.mark.parametrize("params, expected", [
    ({"tissue": "BLO"}, ["SCA1"]),
    ({"cell_type": "gm12"}, ["SCA1"]),
    ({"assay": "micro"}, ["SCA2"]),
    ({"disease": "Healthy"}, ["SCA1"]),
])
def test_aliases_keep_substring_semantics(client, params, expected):
    assert ids(client.get(F, params=params)) == expected


def test_alias_and_full_name_agreeing_is_fine(client):
    assert ids(client.get(F, params={"tissue": "blood", "AtlasTissue": "blood"})) == ["SCA1"]


def test_alias_and_full_name_conflict_is_400(client):
    res = client.get(F, params={"tissue": "cervix", "AtlasTissue": "blood"})
    assert res.status_code == 400
    assert "Conflicting" in res.json()["detail"]


# ── unknown values ───────────────────────────────────────────────────────────────
def test_unknown_value_is_400_with_valid_values(client):
    res = client.get(F, params={"AtlasCellLineage": "bloood"})
    assert res.status_code == 400
    detail = res.json()["detail"]
    assert "bloood" in detail and "blood" in detail and "cervix" in detail


def test_wrong_case_value_suggests_the_right_one(client):
    res = client.get(F, params={"AtlasCellLineage": "Blood"})
    assert res.status_code == 400
    assert "Did you mean 'blood'" in res.json()["detail"]


def test_group_endpoints_validate_values_too(client):
    """filter_group_samples is shared: the decay endpoint gets the same 400."""
    res = client.get("/api/v1/contacts/decay", params={"AtlasCellLineage": "bloood"})
    assert res.status_code == 400
    assert "Unknown value" in res.json()["detail"]


# ── unknown parameters ───────────────────────────────────────────────────────────
def test_unknown_param_is_400_listing_accepted(client):
    res = client.get(F, params={"AtlasCellLinage": "blood"})       # typo
    assert res.status_code == 400
    detail = res.json()["detail"]
    assert "AtlasCellLinage" in detail and "AtlasCellLineage" in detail


def test_cache_buster_is_tolerated(client):
    assert client.get(F, params={"_": "123"}).status_code == 200


@pytest.mark.parametrize("url, params", [
    ("/api/v1/contacts/decay", {"atlas_ids": "SCA1", "lineage": "blood"}),
    ("/api/v1/regions/compare_groups", {"chrom": "chr1", "start": 0, "end": 1000000,
                                        "AtlasCellLineage_A": "blood", "AtlasCellLineage_C": "x"}),
    ("/api/v1/promoters/query_promoter_profile", {"gene_id": "GENE1", "AtlasCellLinage": "blood"}),
    ("/api/v1/compartments/rank_profile", {"chrom": "chr1", "resolution": "50kbp", "Lineage": "blood"}),
    ("/api/v1/files/manifest", {"atlas_ids": "SCA1", "AtlasCellLinage": "blood"}),
])
def test_cohort_endpoints_reject_unknown_params(client, url, params):
    res = client.get(url, params=params)
    assert res.status_code == 400, res.text
    assert "Unknown query parameter" in res.json()["detail"]


def test_declared_params_used_by_the_web_app_still_pass_the_check(client):
    """job=true and min_cis_contacts are what the frontend adds to heavy queries; they are
    declared, so the strict check must let them through (the request may fail later for
    fixture reasons, but not with the unknown-parameter 400)."""
    res = client.get("/api/v1/regions/compare_groups", params={
        "chrom": "chr1", "start": 0, "end": 1000000, "resolution": "50kbp",
        "AtlasCellLineage_A": "blood", "AtlasCellLineage_B": "cervix",
        "min_cis_contacts": 0, "job": "false"})
    assert "Unknown query parameter" not in res.text


def test_retired_names_keep_their_specific_message(client):
    res = client.get(F, params={"organ": "blood"})
    assert res.status_code == 400
    assert "removed in release 2" in res.json()["detail"]


def test_openapi_lists_the_new_filter_params(client):
    params = {p["name"] for p in client.get("/api/openapi.json").json()["paths"][F]["get"]["parameters"]}
    assert {"AtlasCellLineage", "AtlasCellType", "Assay", "min_cis_contacts", "cell_type", "tissue"} <= params
