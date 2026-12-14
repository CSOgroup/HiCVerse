"""Your regions: BED parsing, the interval aggregation, the embargo minimum and the HTTP contract.

The aggregation runs polars-bio's SQL interval join on a tiny synthetic domains table, with every expected
number worked out by hand below. The HTTP tests stop before .apply_async() (no broker needed).
"""
import gzip

import polars as pl
import pytest

import config
from services import region_annotation as R

URL = "/api/v1/exports/regions"


# ── BED parsing ─────────────────────────────────────────────────────────────────────────

def test_read_bed_plain_gzip_header_aliases_and_other_chromosomes():
    text = "track name=x\n#comment\nchrom\tstart\tend\n1\t100\t200\tpeakA\nchrX\t5\t10\t.\nchrY\t1\t2\nchrM\t1\t2\n"
    for data in (text.encode(), gzip.compress(text.encode())):
        df, notes = R.read_bed(data, max_regions=10, max_width=1000)
        assert df["chrom"].to_list() == ["chr1", "chrX"]
        assert df["name"].to_list() == ["peakA", None]
        assert notes == {"n_regions": 2, "skipped_other_chromosomes": 2}


@pytest.mark.parametrize("text,msg", [
    ("chr1\t100\n", "at least 3 columns"),
    ("chr1\t1\t2\nchr1\tx\t5\n", "integers"),
    ("chr1\t200\t100\n", "start < end"),
    ("chr1\t0\t5000\n", "maximum"),
    ("chr1\t0\t5\n" * 4, "More than 3"),
    ("chrY\t0\t5\n", "No regions"),
])
def test_read_bed_rejects_bad_input(text, msg):
    with pytest.raises(R.RegionInputError, match=msg):
        R.read_bed(text.encode(), max_regions=3, max_width=1000)


def test_read_bed_rejects_binary():
    with pytest.raises(R.RegionInputError, match="not text"):
        R.read_bed(b"\xff\xfe\x00\x01", max_regions=3, max_width=1000)


# ── aggregation ─────────────────────────────────────────────────────────────────────────

@pytest.fixture
def domains(tmp_path):
    """Three maps on chr1. M1, M2 lineage L1; M3 lineage L2. M3 has no TAD calls."""
    rows = [
        # AtlasID kind     start end  label
        ("M1", "calder", 0,   100, "A.1.1"),
        ("M1", "calder", 100, 200, "B.2.2"),
        ("M1", "tad",    0,   180, None),
        ("M2", "calder", 0,   140, "A.2.1"),
        ("M2", "calder", 140, 200, "B.1.1"),
        ("M2", "tad",    120, 200, None),
        ("M3", "calder", 0,   200, "B.2.2"),
    ]
    df = pl.DataFrame(rows, schema={"AtlasID": pl.Utf8, "kind": pl.Utf8, "start": pl.Int32, "end": pl.Int32,
                                    "label": pl.Utf8}, orient="row").with_columns(pl.lit("chr1").alias("chrom"))
    p = tmp_path / "domains.parquet"
    df.select("AtlasID", "kind", "chrom", "start", "end", "label").write_parquet(p)
    return p


def test_majority_label_distinct_maps_and_tad_rule(domains):
    # region [80, 150): M1 = 20 bp A.1.1 + 50 bp B.2.2 -> B.2.2; M2 = 60 bp A.2.1 + 10 bp B.1.1 -> A.2.1;
    # M3 -> B.2.2. TADs: M1 covers 70/70 (in), M2 covers 30/70 (< half, out); M3 has no TAD calls.
    regions, _ = R.read_bed(b"chr1\t80\t150\tr0\n", max_regions=10, max_width=1000)
    res, s = R.annotate(regions, {"M1": "L1", "M2": "L1", "M3": "L2"}, str(domains))
    allr = res.filter(pl.col("lineage") == "all").row(0, named=True)
    assert allr["n_maps"] == 3
    assert allr["frac_A"] == pytest.approx(1 / 3) and allr["frac_B"] == pytest.approx(2 / 3)
    assert allr["frac_B.2.2"] == pytest.approx(2 / 3) and allr["frac_A.2.1"] == pytest.approx(1 / 3)
    assert allr["n_tad_maps"] == 2 and allr["n_in_tad"] == 1 and allr["frac_in_tad"] == pytest.approx(0.5)
    l1 = res.filter(pl.col("lineage") == "L1").row(0, named=True)
    assert l1["n_maps"] == 2 and l1["frac_A"] == pytest.approx(0.5)
    l2 = res.filter(pl.col("lineage") == "L2").row(0, named=True)
    assert l2["n_maps"] == 1 and l2["frac_B"] == 1.0
    assert s["n_regions"] == 1 and s["n_maps"] == 3


def test_touching_intervals_do_not_overlap(domains):
    # [100, 140) touches M1's A.1.1 [0,100) only at 100: half-open, so M1 is B.2.2 there
    regions, _ = R.read_bed(b"chr1\t100\t140\n", max_regions=10, max_width=1000)
    res, _ = R.annotate(regions, {"M1": "L1"}, str(domains))
    assert res.filter(pl.col("lineage") == "all")["frac_B.2.2"].to_list() == [1.0]


def test_cohort_restricts_maps(domains):
    regions, _ = R.read_bed(b"chr1\t10\t20\n", max_regions=10, max_width=1000)
    res, _ = R.annotate(regions, {"M3": "L2"}, str(domains))
    allr = res.filter(pl.col("lineage") == "all").row(0, named=True)
    assert allr["n_maps"] == 1 and allr["frac_B"] == 1.0


def test_small_groups_are_suppressed(domains):
    regions, _ = R.read_bed(b"chr1\t10\t20\n", max_regions=10, max_width=1000)
    res, s = R.annotate(regions, {"M1": "L1", "M2": "L1", "M3": "L2"}, str(domains), min_group=2)
    l2 = res.filter(pl.col("lineage") == "L2").row(0, named=True)
    assert l2["suppressed"] and l2["frac_A"] is None and l2["n_in_tad"] is None
    assert not res.filter(pl.col("lineage") == "all")["suppressed"][0]
    assert [d["lineage"] for d in s["by_lineage"]] == ["L1"]


# ── HTTP contract ───────────────────────────────────────────────────────────────────────

def _post(client, text=b"chr1\t0\t100\n", **form):
    return client.post(URL, files={"file": ("r.bed", text, "text/plain")}, data=form)


def test_disabled_by_default(client, monkeypatch):
    monkeypatch.setattr(config, "REGIONS_ENABLED", False)
    assert _post(client).status_code == 404
    assert client.get("/api/v1/site/config").json()["regions_enabled"] is False


def test_enabled_rejects_bad_bed_and_unknown_maps(client, monkeypatch):
    monkeypatch.setattr(config, "REGIONS_ENABLED", True)
    monkeypatch.setattr(config, "DOWNLOADS_EMBARGO", False)
    assert _post(client, text=b"chr1\t5\n").status_code == 400
    assert _post(client, text=b"").status_code == 400
    assert _post(client, atlas_ids=["NOPE"]).status_code == 404


def test_embargo_requires_a_minimum_cohort(client, monkeypatch):
    monkeypatch.setattr(config, "REGIONS_ENABLED", True)
    monkeypatch.setattr(config, "DOWNLOADS_EMBARGO", True)
    monkeypatch.setattr(config, "REGIONS_MIN_GROUP", 10)
    r = _post(client, atlas_ids=["SCA1", "SCA2"])
    assert r.status_code == 400 and "at least 10" in r.json()["detail"]


def test_status_rejects_a_non_uuid_job(client, monkeypatch):
    monkeypatch.setattr(config, "REGIONS_ENABLED", True)
    assert client.get(f"{URL}/not-a-uuid/download").status_code == 404
