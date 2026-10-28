"""compare_groups' cache key must cover every parameter that changes the answer.

min_cis_contacts decides which samples enter each group. It was missing from the key, so a
request with a depth floor and one without shared a cache entry: the second got the first's
groups (wrong n_samples, wrong matrices) with no error. The promoter endpoints and
rank_profile already keyed on it.
"""
import routers.regions as regions


def _keys_for(client, monkeypatch, params_list):
    seen = []

    async def fake_cached_json(key, compute, *a, **kw):
        seen.append(key)          # record the key; never run the query
        return {}

    monkeypatch.setattr(regions, "cached_json", fake_cached_json)
    base = {"chrom": "chr1", "start": 1_000_000, "end": 2_000_000, "resolution": "100kbp",
            "AtlasCellLineage_A": "blood", "AtlasCellLineage_B": "cervix"}
    for extra in params_list:
        # The stub's {} then fails the endpoint's response model; only the key matters.
        try:
            client.get("/api/v1/regions/compare_groups", params={**base, **extra})
        except Exception:
            pass
    assert len(seen) == len(params_list), "compare_groups never reached the cache"
    return seen


def test_min_cis_contacts_changes_the_cache_key(client, monkeypatch):
    without, floor_a, floor_b = _keys_for(
        client, monkeypatch, [{}, {"min_cis_contacts": 1e6}, {"min_cis_contacts": 5e6}])
    assert len({without, floor_a, floor_b}) == 3


def test_same_request_same_cache_key(client, monkeypatch):
    a, b = _keys_for(client, monkeypatch,
                     [{"min_cis_contacts": 1e6}, {"min_cis_contacts": 1e6}])
    assert a == b
