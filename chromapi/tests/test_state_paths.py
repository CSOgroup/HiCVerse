"""Tests for `state.load()` itself — the one startup path the contract suite skips.

`tests/conftest.py` injects a synthetic AppState and hands back a TestClient *without*
a `with` block, so the app lifespan never runs and `state.load()` is never exercised.
That blind spot let a *moved* data file (MCOOL_FILE_ATT) crash startup with an
uncaught FileNotFoundError while CI stayed green.

These tests build a throwaway DATA_ROOT out of tmp_path and monkeypatch the path
constants that `state` imported at module load, so they read no real data and stay
CI-safe. Nothing here asserts that production files exist — CI runs dataless.
"""
import json
from pathlib import Path

import polars as pl
import pytest

import state as state_module
from state import state


def _write_fixture_root(root, *, with_mcool_table: bool):
    """Lay out the minimum tree `state.load()` reads. Returns a kwargs dict of paths."""
    lookups = root / "lookup_tables"
    lookups.mkdir(parents=True)

    master = root / "master.csv"
    master.write_text("AtlasID,AtlasCellType,QCScore\nSCA1,GM12878,1.5\nSCA2,HeLa,\n")

    uuids = root / "uuids.tsv"
    uuids.write_text("AtlasID\tmcool_UUID\tsubcomp_UUID\nSCA1\tuuid-a\tuuid-b\nSCA2\tuuid-c\tuuid-d\n")

    bin_paths = {}
    for res in ("10kbp", "50kbp", "100kbp"):
        p = root / f"bins_{res}.tsv"
        # No header, 4 columns: BinID / chrom / start / end.
        p.write_text("0\tchr1\t0\t10000\n1\tchr1\t10000\t20000\n")
        bin_paths[res] = str(p)

    (lookups / "chr_to_prom.json").write_text(json.dumps({"chr1": ["GENE1"]}))
    (lookups / "promoter_lookup_10kbp.json").write_text(json.dumps({"GENE1": [0], "GENE2": [1]}))
    (lookups / "AtlasID_to_chromAPI.json").write_text(json.dumps({"SCA1": 0, "SCA2": 1}))
    (lookups / "l1CHARITEintact_lookup_10kbp.json").write_text(json.dumps({"L1A": [0]}))

    mcool = root / "mcool_fileInfo.tsv"
    if with_mcool_table:
        mcool.write_text(
            "AtlasID\tPath\tAvailableResolutions\tNormalizations\n"
            "SCA1\t/data/a.mcool\t10000,50000\tKR\n"
        )

    return {
        "META_MASTER": master,
        "META_HIGLASS_UUIDS": uuids,
        "MCOOL_FILE_ATT": mcool,
        "BIN_TABLES_PATHS": bin_paths,
        "LOOKUP_DIR": lookups,
    }


@pytest.fixture
def loaded_state(tmp_path, monkeypatch):
    """Point `state`'s module-level path constants at a tmp fixture tree, then restore.

    `state.py` does `from config import META_MASTER, ...`, so the names to patch live on
    the `state` module, not on `config`.
    """
    def _load(*, with_mcool_table: bool):
        paths = _write_fixture_root(tmp_path / "data", with_mcool_table=with_mcool_table)
        for name, value in paths.items():
            monkeypatch.setattr(state_module, name, value)
        state.load()
        return state

    # The AppState singleton is shared with every other test in the session; put the
    # fields load() touches back afterwards so ordering can't matter.
    snapshot = {k: getattr(state, k) for k in vars(state)}
    yield _load
    for k, v in snapshot.items():
        setattr(state, k, v)


def test_load_survives_a_missing_optional_mcool_table(loaded_state):
    """Regression: a moved MCOOL_FILE_ATT used to raise FileNotFoundError and abort startup.

    Nothing reads FILE_ATT, so its absence must degrade to None rather than taking down
    every endpoint — including the ones that never touch it.
    """
    s = loaded_state(with_mcool_table=False)

    assert s.FILE_ATT is None
    # The mandatory tables still loaded, i.e. we degraded rather than bailed out.
    assert s.M_main is not None
    assert s.M_main.height == 2
    assert set(s.BIN_TABLES) == {"10kbp", "50kbp", "100kbp"}


def test_load_reads_the_mcool_table_when_present(loaded_state):
    s = loaded_state(with_mcool_table=True)

    assert s.FILE_ATT is not None
    assert s.FILE_ATT.columns == ["AtlasID", "Path", "AvailableResolutions", "Normalizations"]


def test_load_names_every_missing_metadata_file(tmp_path, monkeypatch):
    """A partial metadata move must report all missing files at once, not just the first.

    `state.load()` reads ten files in sequence, so without the pre-flight check the first
    absent one raised a bare FileNotFoundError naming only itself — you fixed it, restarted,
    and hit the next. Deleting three here asserts a single RuntimeError lists all three.
    """
    paths = _write_fixture_root(tmp_path / "data", with_mcool_table=True)
    for name, value in paths.items():
        monkeypatch.setattr(state_module, name, value)

    paths["META_HIGLASS_UUIDS"].unlink()
    (paths["LOOKUP_DIR"] / "AtlasID_to_chromAPI.json").unlink()
    Path(paths["BIN_TABLES_PATHS"]["50kbp"]).unlink()

    with pytest.raises(RuntimeError) as excinfo:
        state.load()

    message = str(excinfo.value)
    assert "META_HIGLASS_UUIDS" in message
    assert "AtlasID_to_chromAPI.json" in message
    assert "BIN_TABLES[50kbp]" in message
    # The ones still on disk must not be reported as missing.
    assert "META_MASTER" not in message
    assert "chr_to_prom.json" not in message


def test_load_wires_up_lookups_and_derived_fields(loaded_state):
    s = loaded_state(with_mcool_table=True)

    # HiGlass UUIDs are left-joined onto the master table.
    assert {"mcool_UUID", "subcomp_UUID"} <= set(s.M_main.columns)
    # ID_TO_SAMPLE is derived by inverting SAMPLE_TO_ID.
    assert s.SAMPLE_TO_ID == {"SCA1": 0, "SCA2": 1}
    assert s.ID_TO_SAMPLE == {0: "SCA1", 1: "SCA2"}
    # PROMOTER_GENES is the sorted key set of PROM_LOOKUP (frontend autocomplete).
    assert s.PROMOTER_GENES == ["GENE1", "GENE2"]
    # Null floats are filled with 0 at load time.
    assert s.M_main.filter(pl.col("AtlasID") == "SCA2")["QCScore"].item() == 0


# ---------------------------------------------------------------------------
# Import-time data dependencies
# ---------------------------------------------------------------------------

def test_services_loops_imports_without_reading_data():
    """services.loops must not read metadata at import time.

    It used to build its bin table and ChromAPI_ID->AtlasID map at module scope. That
    module is imported *lazily* (inside the Celery task body in tasks.py), so those
    reads bypassed state.load()'s pre-flight check entirely and a moved metadata file
    surfaced as a bare FileNotFoundError on the worker, mid-job. CI's `import main`
    smoke test cannot catch it either — nothing imports this module at startup.

    The whole suite runs dataless (DATA_ROOT=/data is not mounted), so simply importing
    the module here is the assertion: if anything moves back to module scope, this
    fails at collection time.
    """
    import services.loops as loops

    assert loops._BIN_TABLES == {}, "bin table was populated at import time"
    assert loops._ID_TO_ATLAS is None, "ID_TO_ATLAS was populated at import time"


def test_loops_lazy_loaders_name_the_missing_file(tmp_path, monkeypatch):
    """A missing metadata file should say which file and which variable to set.

    Paths are monkeypatched to a known-absent location rather than relying on the
    suite's dataless environment, so this stays deterministic if someone runs pytest
    on a box where /data *is* populated. The caches are cleared too, since a previous
    test in the same process may have filled them.
    """
    import services.loops as loops

    missing = tmp_path / "absent"
    monkeypatch.setattr(loops, "BIN_TABLES_PATHS", {"10kbp": str(missing / "bins.tsv")})
    monkeypatch.setattr(loops, "META_MASTER", str(missing / "master.csv"))
    monkeypatch.setattr(loops, "_BIN_TABLES", {})
    monkeypatch.setattr(loops, "_ID_TO_ATLAS", None)

    with pytest.raises(RuntimeError, match="Bin table missing"):
        loops._bin_table("10kbp")

    with pytest.raises(RuntimeError, match="Master metadata table missing"):
        loops._id_to_atlas()
