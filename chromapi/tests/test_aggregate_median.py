"""aggregate_region_contacts: median over the whole group, absent pixels as zero.

Hi-C is stored sparse, so a sample with no contact at a pixel has no row there. The median
used to be taken over the rows present only -- over the samples that happened to see a
contact -- which at 10 kb long range reported contact where most samples had none. A null
value is different: the sample was not balanced on this chromosome, so it leaves the group.
"""
import math

import polars as pl
import pytest

import services.region as region

PIXELS = {  # (BinID1, BinID2) -> {sample: value}; a missing sample = no row = 0 contacts
    (0, 0): {"S1": 1.0, "S2": 2.0, "S3": 3.0, "S4": 4.0},
    (0, 5): {"S1": 4.0, "S2": 8.0},
    (0, 9): {"S1": 10.0},
}
UNBALANCED = "S5"   # rows present, every value null


def _frame(pixels, unbalanced=None):
    rows = []
    for (b1, b2), vals in pixels.items():
        for sample, v in vals.items():
            rows.append((b1, b2, sample, v))
        if unbalanced:
            rows.append((b1, b2, unbalanced, None))
    return pl.DataFrame(
        {"BinID1": [r[0] for r in rows], "BinID2": [r[1] for r in rows],
         "AtlasID": [r[2] for r in rows], "KR_OE": [r[3] for r in rows]},
        schema_overrides={"KR_OE": pl.Float32},
    ).with_columns(
        chrom1=pl.lit("chr1"), chrom2=pl.lit("chr1"),
        start1=pl.col("BinID1") * 10_000, end1=pl.col("BinID1") * 10_000 + 10_000,
        start2=pl.col("BinID2") * 10_000, end2=pl.col("BinID2") * 10_000 + 10_000,
        dist=pl.col("BinID2") - pl.col("BinID1"),
    )


@pytest.fixture
def aggregate(monkeypatch):
    def run(frame):
        monkeypatch.setattr(region, "_validate_region", lambda *a, **kw: None)
        monkeypatch.setattr(region, "query_region_contacts", lambda **kw: frame)
        out = region.aggregate_region_contacts("chr1", 0, 100_000, ["S1"], "10kbp", "KR_OE")
        return {(r["BinID1"], r["BinID2"]): r for r in out.to_dicts()}
    return run


def _log2(v):
    return None if v <= 0 else math.log2(v)


def test_absent_pixels_count_as_zero(aggregate):
    got = aggregate(_frame(PIXELS))
    # group of 4 (S1-S4); sorted with zeros: [1,2,3,4] [0,0,4,8] [0,0,0,10]
    assert got[(0, 0)]["log2_median"] == pytest.approx(_log2(2.5))
    assert got[(0, 5)]["log2_median"] == pytest.approx(_log2(2.0))   # was 6.0 when zeros were dropped
    assert got[(0, 9)]["log2_median"] is None                        # was 10.0: 3 of 4 saw nothing


def test_unbalanced_sample_leaves_the_group(aggregate):
    # S5 has rows but every value null. Counted as zeros it would pull (0,0) down to
    # median [0,1,2,3,4] = 2; left out, the result is unchanged from the 4-sample group.
    with_s5 = aggregate(_frame(PIXELS, unbalanced=UNBALANCED))
    without = aggregate(_frame(PIXELS))
    for px in PIXELS:
        assert with_s5[px]["log2_median"] == without[px]["log2_median"]


def test_odd_group_takes_the_middle_value(aggregate):
    got = aggregate(_frame({(0, 0): {"S1": 5.0, "S2": 9.0, "S3": 7.0},
                            (0, 3): {"S1": 5.0, "S2": 9.0}}))
    assert got[(0, 0)]["log2_median"] == pytest.approx(_log2(7.0))   # [5,7,9]
    assert got[(0, 3)]["log2_median"] == pytest.approx(_log2(5.0))   # [0,5,9]


def test_counts_still_describe_the_observing_samples(aggregate):
    got = aggregate(_frame(PIXELS, unbalanced=UNBALANCED))
    assert (got[(0, 5)]["n_samples"], got[(0, 5)]["n_contacts"]) == (2, 2)
