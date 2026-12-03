"""Release metadata from the store with a local backup (core/release_meta.py) and its endpoints."""
import json
from pathlib import Path

import pytest

from core import release_meta

WEB = "AtlasID\tAtlasCellType\tPerturbed\ttotal_cis_contacts\tclusters\nSCA1\tGM12878\tNo\t1.5e8\t3\nSCA2\tHeLa\tYes\t2.0e7\t\n"
MANIFEST_TSV = ("AtlasID\tn_chromosomes\tchromosomes\tchrom_naming\thas_chrY\thas_chrM\tresolutions\tnormalizations\t"
                "normalizations_all_resolutions\tweight_points_to\tsize_gb\n"
                "SCA1\t24\tchr1;chr2;chrY\tchr1\ttrue\tfalse\t10kbp;50kbp\tICE;KR;weight\tICE;weight\tICE (cis)\t0.8\n"
                "SCA2\t23\tchr1;chr2\tchr1\tfalse\tfalse\t10kbp\tICE;weight\tICE;weight\tICE (cis)\t0.5\n")
MANIFEST_JSON = {"release": "r2.0", "file_type": "mcool", "n_samples": 2,
                 "samples": {"SCA1": {"weight_points_to": "ICE (cis)"}, "SCA2": {"weight_points_to": "ICE (cis)"}}}


@pytest.fixture
def release_dir(tmp_path):
    rel = tmp_path / "releases" / "r2.0" / "metadata"
    (rel / "tables").mkdir(parents=True)
    (rel / "file_attributes").mkdir()
    (rel / "tables" / "hv_metadata_web.tsv").write_text(WEB)
    (rel / "file_attributes" / "hv_file_attributes_mcool.tsv").write_text(MANIFEST_TSV)
    (rel / "file_attributes" / "hv_file_attributes_mcool.json").write_text(json.dumps(MANIFEST_JSON))
    return rel


def test_fetch_copies_release_files_into_the_backup(release_dir, tmp_path):
    cache = tmp_path / "cache"
    files = release_meta.fetch(str(release_dir), cache)
    assert set(files) == set(release_meta.FILES)
    assert all(Path(p).exists() and str(p).startswith(str(cache)) for p in files.values())
    assert release_meta.STATUS["source"] == "store" and release_meta.STATUS["release"] == "r2.0"


def test_unreachable_store_falls_back_to_the_backup(release_dir, tmp_path):
    cache = tmp_path / "cache"
    release_meta.fetch(str(release_dir), cache)                    # a good copy exists
    release_meta.fetch(str(tmp_path / "gone" / "metadata"), cache)  # store "down"
    assert release_meta.STATUS["source"] == "backup"
    assert (cache / "tables/hv_metadata_web.tsv").read_text() == WEB


def test_no_store_and_no_backup_is_a_clear_error(tmp_path):
    with pytest.raises(RuntimeError, match="no backup"):
        release_meta.fetch(str(tmp_path / "missing" / "metadata"), tmp_path / "empty_cache")


def test_files_attributes_endpoint_serves_the_manifest(client, release_dir, tmp_path, monkeypatch):
    import config
    cache = tmp_path / "cache"
    release_meta.fetch(str(release_dir), cache)
    monkeypatch.setattr(config, "META_URI", str(release_dir))
    monkeypatch.setattr(config, "META_CACHE_DIR", cache)
    r = client.get("/api/v1/files/attributes")
    assert r.status_code == 200, r.text
    assert r.json()["samples"]["SCA1"]["weight_points_to"] == "ICE (cis)"
    assert r.headers.get("x-hicverse-release") == "r2.0"
    src = client.get("/api/v1/metadata/source").json()
    assert src["release"] == "r2.0" and src["source"] in ("store", "backup")


def test_files_attributes_404_without_a_release(client, monkeypatch):
    import config
    monkeypatch.setattr(config, "META_URI", None)
    assert client.get("/api/v1/files/attributes").status_code == 404


def test_state_load_reads_the_release_table_and_maps_the_manifest(release_dir, tmp_path, monkeypatch):
    """The served table comes from the release; the manifest's ';' lists become the columns Browse already reads."""
    import state as state_mod
    monkeypatch.setattr(state_mod, "META_URI", str(release_dir))
    monkeypatch.setattr(state_mod, "META_CACHE_DIR", tmp_path / "cache")
    s = state_mod.AppState()
    files = release_meta.fetch(str(release_dir), tmp_path / "cache")
    import polars as pl
    m = pl.read_csv(files["file_attributes/hv_file_attributes_mcool.tsv"], separator="\t", infer_schema_length=0)
    ren = {"resolutions": "AvailableResolutions", "normalizations": "Normalizations",
           "normalizations_all_resolutions": "NormalizationsAllRes", "chromosomes": "Chromosomes"}
    s.FILE_ATT = m.rename(ren).with_columns([pl.col(v).str.replace_all(";", ",") for v in ren.values()])
    master = pl.read_csv(files["tables/hv_metadata_web.tsv"], separator="\t")
    out = s._attach_file_attributes(master)
    row = out.filter(pl.col("AtlasID") == "SCA1").row(0, named=True)
    assert row["AvailableResolutions"] == "10kbp,50kbp" and row["NormalizationsAllRes"] == "ICE,weight"
    assert row["weight_points_to"] == "ICE (cis)" and row["hasChrY"] is True and row["nChromosomes"] == 3
    assert "Perturbed" in out.columns and "cis_qc" not in out.columns
