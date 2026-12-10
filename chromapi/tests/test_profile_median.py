"""Anchored profiles (promoter, intact L1): group median with absent pixels counted as zero.

The profiles used to take the median over stored rows only. Hi-C is stored sparse, so at long
range most samples have no row and the median was taken over the few that saw a contact --
inflated with distance, and more for deeper groups. region.group_median_profile applies the
rule aggregate_region_contacts uses for region windows.
"""
import polars as pl
import pytest

import services.promoters as promoters
import services.region as region
from state import state

NAN = float("nan")
IDS = {"S1": 1, "S2": 2, "S3": 3, "S4": 4, "S5": 5}


def _rows(rows):
    """rows: (target_bin, AtlasID, oe)."""
    return pl.DataFrame({"target_bin": [r[0] for r in rows], "AtlasID": [r[1] for r in rows],
                         "oe": [r[2] for r in rows]}, schema_overrides={"oe": pl.Float32})


@pytest.fixture
def median(monkeypatch):
    def run(rows, samples, unbalanced=()):
        monkeypatch.setattr(state, "SAMPLE_TO_ID", IDS, raising=False)
        monkeypatch.setattr(region, "_balanced_on_chromosome",
                            lambda chrom, res, col, ids: {i: i not in {IDS[a] for a in unbalanced}
                                                          for i in ids})
        out, stats = region.group_median_profile(_rows(rows), ["target_bin"], "oe",
                                                 list(samples), "chr1", "10kbp")
        return {r["target_bin"]: r for r in out.to_dicts()}, stats
    return run


BASE = [(0, "S1", 1.0), (0, "S2", 2.0), (0, "S3", 3.0), (0, "S4", 4.0),
        (5, "S1", 4.0), (5, "S2", 8.0),
        (9, "S1", 10.0)]


def test_absent_pixels_count_as_zero(median):
    got, stats = median(BASE, ["S1", "S2", "S3", "S4"])
    assert stats == {"n_requested": 4, "n_unbalanced": 0, "n_group": 4}
    assert got[0]["median_oe"] == 2.5          # [1,2,3,4]
    assert got[5]["median_oe"] == 2.0          # [0,0,4,8]; stored-only gave 6
    assert got[9]["median_oe"] == 0.0          # [0,0,0,10]; stored-only gave 10
    assert (got[5]["n_samples"], got[5]["n_contacts"]) == (2, 2)


def test_unbalanced_sample_leaves_the_group(median):
    got, stats = median(BASE + [(0, "S5", None), (5, "S5", None)], ["S1", "S2", "S3", "S4", "S5"],
                        unbalanced={"S5"})
    assert stats == {"n_requested": 5, "n_unbalanced": 1, "n_group": 4}
    assert got[0]["median_oe"] == 2.5 and got[5]["median_oe"] == 2.0


def test_masked_pixel_only_shrinks_its_denominator(median):
    got, stats = median(BASE + [(5, "S3", NAN)], ["S1", "S2", "S3", "S4"])
    assert stats["n_group"] == 4
    assert got[5]["median_oe"] == 4.0          # [0,4,8] over 3
    assert got[0]["median_oe"] == 2.5


def test_several_promoter_bins_give_one_value_per_sample(median):
    # S1 has two stored pixels at bin 5 (two promoter bins): its value is their median, 5.
    got, _ = median([(5, "S1", 4.0), (5, "S1", 6.0), (5, "S2", 1.0)], ["S1", "S2", "S3"])
    assert got[5]["median_oe"] == 1.0          # [0,1,5]
    assert got[5]["n_contacts"] == 3 and got[5]["n_samples"] == 2


def test_promoter_profile_uses_the_group_median(monkeypatch):
    monkeypatch.setattr(state, "SAMPLE_TO_ID", IDS, raising=False)
    monkeypatch.setattr(state, "PROM_LOOKUP", {"G": [100]}, raising=False)
    monkeypatch.setattr(state, "PROM_TO_CHROM", {"G": "chr1"}, raising=False)
    monkeypatch.setattr(region, "_balanced_on_chromosome", lambda c, r, v, ids: {i: True for i in ids})
    rows = [(100, 100, "S1", 1.0), (100, 100, "S2", 3.0), (100, 102, "S1", 4.0)]
    contacts = pl.DataFrame({
        "BinID1": [r[0] for r in rows], "BinID2": [r[1] for r in rows],
        "chrom1": ["chr1"] * 3, "start1": [r[0] * 10_000 for r in rows], "end1": [r[0] * 10_000 + 10_000 for r in rows],
        "chrom2": ["chr1"] * 3, "start2": [r[1] * 10_000 for r in rows], "end2": [r[1] * 10_000 + 10_000 for r in rows],
        "AtlasID": [r[2] for r in rows], "oe": [r[3] for r in rows],
    })
    monkeypatch.setattr(promoters, "query_promoter_contacts", lambda **kw: contacts)
    out = promoters.query_promoter_contact_profile("G", ["S1", "S2", "S3"], max_bin_distance=3)
    got = {r["relative_bin"]: r for r in out.to_dicts()}
    assert got[0]["median_oe"] == 1.0          # [0,1,3]; stored-only gave 2
    assert got[2]["median_oe"] == 0.0          # [0,0,4]; stored-only gave 4
    assert got[-3]["median_oe"] == 0.0 and len(got) == 7
    assert got[0]["log2_median_oe"] == 0.0     # median 1 -> log2 0
    # median 0 (no group sample contacts the bin): log2 undefined -> null, never 0 (= O/E 1)
    assert got[2]["log2_median_oe"] is None
    assert got[-3]["log2_median_oe"] is None
