"""aggregate_region_contacts: median over the whole group, absent pixels as zero.

Mocked at the contact-table scan, NOT at query_region_contacts: the earlier version of these
tests replaced query_region_contacts and so skipped _clean_numeric, which fills null oe with
0.0. The tests passed while production counted unbalanced samples as zeros. Everything
between the scan and the aggregate now runs for real.
"""
import math

import polars as pl
import pytest

import services.region as region

IDS = {"S1": 1, "S2": 2, "S3": 3, "S4": 4, "S5": 5, "S6": 6}
NAN = float("nan")


def _scan(rows):
    """rows: (BinID1, BinID2, sample, oe) -> the frame _scan_region_data would yield."""
    return pl.DataFrame({
        "BinID1": [r[0] for r in rows], "BinID2": [r[1] for r in rows],
        "dist": [r[1] - r[0] for r in rows], "band_id": [0] * len(rows),
        "band_bucket": [0] * len(rows),
        "raw_count": [None if r[3] is None or r[3] != r[3] else int(r[3] * 10) for r in rows],
        "balanced": [r[3] for r in rows], "oe": [r[3] for r in rows],
        "ChromAPI_ID": [IDS[r[2]] for r in rows],
    }, schema_overrides={"oe": pl.Float32, "balanced": pl.Float32,
                         "raw_count": pl.Int32, "BinID1": pl.Int32, "BinID2": pl.Int32,
                         "dist": pl.Int32, "ChromAPI_ID": pl.Int32})


@pytest.fixture
def aggregate(monkeypatch):
    bins = pl.DataFrame({"BinID": list(range(20)), "chrom": ["chr1"] * 20,
                         "start": [i * 10_000 for i in range(20)],
                         "end": [i * 10_000 + 10_000 for i in range(20)]})
    meta = pl.DataFrame({"ChromAPI_ID": list(IDS.values()), "AtlasID": list(IDS),
                         "AtlasCellLineage": ["x"] * len(IDS)})

    def run(rows, samples, unbalanced_chrom=()):
        # Chromosome-level balance is its own unit (tested below on a real parquet file);
        # here each test states it explicitly.
        monkeypatch.setattr(region, "_balanced_on_chromosome",
                            lambda chrom, res, col, ids: {i: i not in {IDS[a] for a in unbalanced_chrom}
                                                          for i in ids})
        monkeypatch.setattr(region, "get_sample_to_id", lambda: IDS)
        monkeypatch.setattr(region, "_validate_region",
                            lambda *a, **kw: (list(samples), [IDS[s] for s in samples]))
        monkeypatch.setattr(region, "get_region_bin_bounds", lambda **kw: (0, 19))
        monkeypatch.setattr(region, "get_region_max_dist_and_band", lambda a, b: (19, 1))
        monkeypatch.setattr(region, "_scan_region_data", lambda **kw: _scan(rows).lazy())
        monkeypatch.setattr(region, "get_bin_table", lambda res: bins)
        monkeypatch.setattr(region, "get_meta_small", lambda: meta)
        df, stats = region.aggregate_region_contacts("chr1", 0, 200_000, list(samples),
                                                     "10kbp", "oe")
        return {(r["BinID1"], r["BinID2"]): r for r in df.to_dicts()}, stats
    return run


BASE = [  # S1-S4 balanced; S4 stores nothing in this window except (0,0)
    (0, 0, "S1", 1.0), (0, 0, "S2", 2.0), (0, 0, "S3", 3.0), (0, 0, "S4", 4.0),
    (0, 5, "S1", 4.0), (0, 5, "S2", 8.0),
    (0, 9, "S1", 10.0),
]
UNBAL = [(b1, b2, "S5", None) for b1, b2 in ((0, 0), (0, 5), (0, 9))]   # KR null throughout


def test_absent_pixels_count_as_zero(aggregate):
    got, stats = aggregate(BASE, ["S1", "S2", "S3", "S4"])
    assert stats == {"n_requested": 4, "n_unbalanced": 0, "n_group": 4}
    assert got[(0, 0)]["median"] == 2.5                     # [1,2,3,4]
    assert got[(0, 5)]["median"] == 2.0                     # [0,0,4,8]; observed-only gave 6
    assert got[(0, 9)]["median"] == 0.0                     # [0,0,0,10]; observed-only gave 10
    assert got[(0, 9)]["log2_median"] is None
    assert got[(0, 5)]["log2_median"] == pytest.approx(1.0)


def test_unbalanced_sample_is_left_out_through_the_real_path(aggregate):
    # S5's nulls pass through query_region_contacts. If they were cleaned to 0.0 (the bug)
    # the group would be 5 and (0,0) = median[0,1,2,3,4] = 2.
    got, stats = aggregate(BASE + UNBAL, ["S1", "S2", "S3", "S4", "S5"], unbalanced_chrom={"S5"})
    assert stats == {"n_requested": 5, "n_unbalanced": 1, "n_group": 4}
    assert got[(0, 0)]["median"] == 2.5
    assert got[(0, 5)]["median"] == 2.0


def test_nan_counts_as_unbalanced_too(aggregate):
    rows = BASE + [(b1, b2, "S5", NAN) for b1, b2 in ((0, 0), (0, 5))]
    got, stats = aggregate(rows, ["S1", "S2", "S3", "S4", "S5"], unbalanced_chrom={"S5"})
    assert stats["n_unbalanced"] == 1 and got[(0, 0)]["median"] == 2.5


def test_requested_sample_with_no_rows_stays_in_the_group(aggregate):
    # S6 stored nothing in the window: zero contacts everywhere, a member of the group.
    got, stats = aggregate(BASE, ["S1", "S2", "S3", "S4", "S6"])
    assert stats == {"n_requested": 5, "n_unbalanced": 0, "n_group": 5}
    assert got[(0, 0)]["median"] == 2.0                     # [0,1,2,3,4]
    assert got[(0, 5)]["median"] == 0.0                     # [0,0,0,4,8]


def test_single_null_pixel_only_shrinks_that_pixel(aggregate):
    rows = BASE + [(0, 5, "S3", None)]                      # S3 balanced, one null pixel
    got, stats = aggregate(rows, ["S1", "S2", "S3", "S4"])
    assert stats["n_group"] == 4
    assert got[(0, 5)]["median"] == 4.0                     # [0,4,8] over 3, not [0,0,4,8]
    assert got[(0, 0)]["median"] == 2.5                     # other pixels unaffected


def test_counts_describe_samples_that_observed_a_contact(aggregate):
    got, _ = aggregate(BASE + UNBAL + [(0, 5, "S3", None)], ["S1", "S2", "S3", "S4", "S5"],
                       unbalanced_chrom={"S5"})
    assert (got[(0, 5)]["n_samples"], got[(0, 5)]["n_contacts"]) == (2, 2)
    assert (got[(0, 0)]["n_samples"], got[(0, 0)]["n_contacts"]) == (4, 4)


def test_odd_group_takes_the_middle_value(aggregate):
    rows = [(0, 0, "S1", 5.0), (0, 0, "S2", 9.0), (0, 0, "S3", 7.0),
            (0, 3, "S1", 5.0), (0, 3, "S2", 9.0)]
    got, _ = aggregate(rows, ["S1", "S2", "S3"])
    assert got[(0, 0)]["median"] == 7.0 and got[(0, 3)]["median"] == 5.0
    assert got[(0, 0)]["log2_median"] == pytest.approx(math.log2(7.0))


def test_default_query_path_returns_masked_as_null(aggregate, monkeypatch):
    # /regionSlice and the export task: a masked / unbalanced value is null, never 0.0.
    aggregate(BASE, ["S1", "S2", "S3", "S4"])              # installs the mocks
    monkeypatch.setattr(region, "_scan_region_data", lambda **kw: _scan(UNBAL).lazy())
    monkeypatch.setattr(region, "_validate_region", lambda *a, **kw: (["S5"], [5]))
    df = region.query_region_contacts("chr1", 0, 200_000, ["S5"], "10kbp", value_col="oe")
    assert df["oe"].null_count() == df.height and df["raw_count"].null_count() == 0


def test_unbalanced_sample_with_no_rows_in_window_is_still_left_out(aggregate):
    # Sparse window: the KR-null sample stored nothing here. Membership comes from the
    # chromosome, so it must not slip into the group as zeros.
    got, stats = aggregate(BASE, ["S1", "S2", "S3", "S4", "S5"], unbalanced_chrom={"S5"})
    assert stats == {"n_requested": 5, "n_unbalanced": 1, "n_group": 4}
    assert got[(0, 0)]["median"] == 2.5


def test_balanced_sample_masked_in_window_stays_in_the_group(aggregate):
    # S4 is balanced on the chromosome but every value in this window is NaN (masked bins):
    # it stays in the group; each masked pixel only shrinks that pixel's denominator.
    rows = [r for r in BASE if r[2] != "S4"] + [(0, 0, "S4", NAN), (0, 5, "S4", NAN), (0, 9, "S4", NAN)]
    got, stats = aggregate(rows, ["S1", "S2", "S3", "S4"])
    assert stats["n_unbalanced"] == 0 and stats["n_group"] == 4
    assert got[(0, 0)]["median"] == 2.0                     # [1,2,3] over 3


def test_pixels_nobody_stored_are_returned_as_zero(aggregate):
    got, _ = aggregate(BASE, ["S1", "S2", "S3", "S4"])
    assert len(got) == 20 * 21 // 2                         # full upper triangle of bins 0-19
    assert got[(3, 12)]["median"] == 0.0 and got[(3, 12)]["log2_median"] is None
    assert (got[(3, 12)]["n_samples"], got[(3, 12)]["n_contacts"]) == (0, 0)


def test_pixel_masked_for_every_sample_has_no_median(aggregate):
    rows = BASE + [(0, 7, s, None) for s in ("S1", "S2", "S3", "S4")]
    got, _ = aggregate(rows, ["S1", "S2", "S3", "S4"])
    assert got[(0, 7)]["median"] is None


def test_balance_probe_reads_the_diagonal_per_chromosome(tmp_path, monkeypatch):
    # Real parquet: sample 1 balanced (diagonal has values), 2 null throughout (not balanced),
    # 3 has off-diagonal NaNs only. 4 has no rows at all: cannot tell, so it is kept.
    f = tmp_path / "group_000.parquet"
    pl.DataFrame({
        "ChromAPI_ID": [1, 1, 2, 2, 3, 3], "dist": [0, 4, 0, 4, 0, 4],
        "oe": [1.5, NAN, None, None, 2.0, NAN],
    }).write_parquet(f)
    monkeypatch.setattr(region, "scan_contacts",
                        lambda res, chrom, ids: pl.scan_parquet(f).filter(pl.col("ChromAPI_ID").is_in(ids)))
    region._BALANCED.clear()
    assert region._balanced_on_chromosome("chr1", "10kbp", "oe", [1, 2, 3, 4]) == \
        {1: True, 2: False, 3: True, 4: True}
    region._BALANCED.clear()


def test_default_query_path_nan_becomes_null_and_values_stay(aggregate, monkeypatch):
    aggregate(BASE, ["S1", "S2", "S3", "S4"])
    rows = [(0, 0, "S1", 1.5), (0, 5, "S1", NAN)]
    monkeypatch.setattr(region, "_scan_region_data", lambda **kw: _scan(rows).lazy())
    monkeypatch.setattr(region, "_validate_region", lambda *a, **kw: (["S1"], [1]))
    df = region.query_region_contacts("chr1", 0, 200_000, ["S1"], "10kbp", value_col="oe")
    got = {(r["BinID1"], r["BinID2"]): r["oe"] for r in df.to_dicts()}
    assert got == {(0, 0): 1.5, (0, 5): None}
