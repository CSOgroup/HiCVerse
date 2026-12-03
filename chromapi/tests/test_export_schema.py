"""Contact exports share one schema, and the loop export reports every loop x sample.

Before: the loop export had no row for a sample with no stored contact at a loop pixel, wrote
raw_count as a float, and lacked dist; the region export added AtlasCellLineage. Now all three
follow services/common.EXPORT_COLUMNS; loop rows that were not stored have raw_count 0,
stored = false, and balanced / oe 0 (null for a sample not balanced on the chromosome).
"""
import polars as pl

import services.loops as loops
from services.common import EXPORT_COLUMNS, to_export_schema

BINS = pl.DataFrame({"BinID": list(range(100, 110)), "chrom": ["chr8"] * 10,
                     "start": [i * 10_000 for i in range(10)], "end": [i * 10_000 + 10_000 for i in range(10)]},
                    schema={"BinID": pl.Int32, "chrom": pl.Utf8, "start": pl.Int64, "end": pl.Int64})
IDS = {1: "SCA1", 2: "SCA2", 3: "SCA3"}


def test_to_export_schema_orders_casts_and_derives():
    df = pl.DataFrame({"oe": [1.5, float("nan")], "AtlasCellLineage": ["x", "y"], "raw_count": [3.0, 0.0],
                       "BinID2": [105, 104], "BinID1": [100, 104], "AtlasID": ["A", "B"],
                       "chrom1": ["chr8"] * 2, "start1": [0, 40_000], "end1": [10_000, 50_000],
                       "chrom2": ["chr8"] * 2, "start2": [50_000, 40_000], "end2": [60_000, 50_000],
                       "balanced": [0.1, None]})
    out = to_export_schema(df)
    assert out.columns == [n for n, _ in EXPORT_COLUMNS]          # AtlasCellLineage dropped
    assert dict(out.schema) == dict(EXPORT_COLUMNS)
    assert out["dist"].to_list() == [5, 0] and out["band_id"].to_list() == [0, 0]
    assert out["oe"].to_list()[1] is None                          # NaN -> null (masked)


def test_loop_export_reports_every_loop_for_every_sample(tmp_path, monkeypatch):
    monkeypatch.setattr(loops, "_bin_table", lambda res: BINS)
    monkeypatch.setattr(loops, "_id_to_atlas", lambda: IDS)
    monkeypatch.setattr(loops, "_balanced_on_chromosome", lambda c, r, v, ids: {i: i != 3 for i in ids})
    # Stored: loop A (100,105) for SCA1 only; loop B (102,103) for SCA1 and SCA2.
    stored = pl.DataFrame({"ChromAPI_ID": [1, 1, 2], "BinID1": [100, 102, 102], "BinID2": [105, 103, 103],
                           "dist": [5, 1, 1], "raw_count": [7, 2, 4], "balanced": [0.01, 0.02, 0.03],
                           "oe": [1.2, 0.9, 1.1]})
    monkeypatch.setattr(loops, "scan_contacts",
                        lambda res, chrom, ids: stored.lazy().filter(pl.col("ChromAPI_ID").is_in(ids)))
    bedpe = pl.DataFrame({"loopID": ["A", "B"], "chrom1": ["chr8"] * 2, "start1": [0, 20_000], "end1": [10_000, 30_000],
                          "chrom2": ["chr8"] * 2, "start2": [50_000, 30_000], "end2": [60_000, 40_000]})
    summary = loops.query_loops_bedpe_chr_to_chunks(bedpe, "chr8", tmp_path, chromapi_ids=[1, 2, 3])
    out = pl.concat([pl.read_parquet(p) for p in summary["path"]]).sort("loopID", "AtlasID")

    assert out.height == 2 * 3                                     # every loop x every sample
    assert out.columns == ["loopID", *[n for n, _ in EXPORT_COLUMNS], "stored"]
    assert out.schema["raw_count"] == pl.Int32
    r = {(x["loopID"], x["AtlasID"]): x for x in out.to_dicts()}
    assert r[("A", "SCA1")]["stored"] and r[("A", "SCA1")]["raw_count"] == 7
    assert not r[("A", "SCA2")]["stored"] and r[("A", "SCA2")]["raw_count"] == 0 and r[("A", "SCA2")]["oe"] == 0.0
    assert r[("A", "SCA3")]["raw_count"] == 0 and r[("A", "SCA3")]["oe"] is None   # not balanced on chr8
    assert r[("B", "SCA2")]["raw_count"] == 4 and r[("B", "SCA1")]["start1"] == 20_000
    assert {x["chrom1"] for x in out.to_dicts()} == {"chr8"}
