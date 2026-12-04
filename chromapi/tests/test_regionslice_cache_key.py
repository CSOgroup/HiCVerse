"""regionSlice: the cache key and the size cap work on sample IDs, not on the characters of the
comma-joined sample string.

The router received `samples` as one string ("SCA00123,SCA00321") and called sorted() / len() on it,
i.e. on its characters. SCA00123 and SCA00321 (and any anagrams) hashed to the same cache key, so the
second request was served the first sample's contacts under the wrong AtlasID; the size cap counted
~9 characters per sample and refused requests about 9x too early.
"""
from fastapi.responses import Response

import routers.regions as regions

BASE = {"chrom": "chr1", "start": 1_000_000, "end": 2_000_000, "resolution": "100kbp"}


def _keys(client, monkeypatch, sample_strings):
    seen = []

    async def fake_cached(key, compute, **kw):
        seen.append(key)              # record the key; never run the query
        return Response(b"[]", media_type="application/json")

    monkeypatch.setattr(regions, "cached_frame_response", fake_cached)
    for s in sample_strings:
        r = client.get("/api/v1/regions/regionSlice", params={**BASE, "samples": s})
        assert r.status_code == 200, r.text
    return seen


def test_anagram_sample_ids_get_different_keys(client, monkeypatch):
    a, b = _keys(client, monkeypatch, ["SCA00123", "SCA00321"])
    assert a != b
    c, d = _keys(client, monkeypatch, ["SCA00012,SCA00021", "SCA00011,SCA00022"])
    assert c != d


def test_same_samples_in_any_order_share_a_key(client, monkeypatch):
    a, b, c = _keys(client, monkeypatch, ["SCA1,SCA2", "SCA2,SCA1", " SCA2 , SCA1,SCA1"])
    assert a == b == c


def test_size_cap_counts_samples_not_characters(client, monkeypatch):
    # 30 samples x chr1:0-2 Mb at 10 kb = 30 x 200 x 201 / 2 = 603,000 cells: well under the cap.
    monkeypatch.setattr(regions, "cached_frame_response",
                        lambda key, compute, **kw: _ok())
    samples = ",".join(f"SCA{i:05d}" for i in range(1, 31))
    r = client.get("/api/v1/regions/regionSlice",
                   params={"chrom": "chr1", "start": 0, "end": 2_000_000, "resolution": "10kbp", "samples": samples})
    assert r.status_code == 200, r.text


async def _ok():
    return Response(b"[]", media_type="application/json")


def test_query_promoter_keeps_404_for_unknown_gene(client):
    r = client.get("/api/v1/promoters/query_promoter", params={"gene_id": "NOPE", "samples": "SCA1"})
    assert r.status_code == 404, r.text
