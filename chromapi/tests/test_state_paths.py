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



def _bin_table_text(extra_chroms=()):
    from config import QUERY_CHROMOSOMES
    rows = ["0\tchr1\t0\t10000", "1\tchr1\t10000\t20000"]
    for i, c in enumerate(list(QUERY_CHROMOSOMES[1:]) + list(extra_chroms), start=2):
        rows.append(f"{i}\t{c}\t0\t10000")
    return "\n".join(rows) + "\n"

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
        # No header, 4 columns: BinID / chrom / start / end. Two bins on chr1, then one
        # per remaining query chromosome: load() refuses a table whose chromosome set is
        # not exactly QUERY_CHROMOSOMES.
        p.write_text(_bin_table_text())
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
def restored_state():
    """Undo whatever load() writes onto the shared AppState singleton.

    Split out of `loaded_state` so tests that call `state.load()` themselves — the ones
    that need to monkeypatch the contact table as well — get the same protection.
    """
    from services import contacts
    snapshot = {k: getattr(state, k) for k in vars(state)}
    yield state
    for k in set(vars(state)) - set(snapshot):      # attributes load() added (CONTACT_SAMPLES)
        delattr(state, k)
    for k, v in snapshot.items():
        setattr(state, k, v)
    contacts.reset()                                  # forget a table a test pointed at


@pytest.fixture
def loaded_state(tmp_path, monkeypatch, restored_state):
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

    return _load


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

    paths["META_MASTER"].unlink()
    (paths["LOOKUP_DIR"] / "AtlasID_to_chromAPI.json").unlink()
    Path(paths["BIN_TABLES_PATHS"]["50kbp"]).unlink()

    with pytest.raises(RuntimeError) as excinfo:
        state.load()

    message = str(excinfo.value)
    assert "META_MASTER" in message
    assert "AtlasID_to_chromAPI.json" in message
    assert "BIN_TABLES[50kbp]" in message
    # The ones still on disk must not be reported as missing.
    assert "chr_to_prom.json" not in message
    assert "BIN_TABLES[10kbp]" not in message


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
    # _id_to_atlas() reads the id map, not the master: the master's own ChromAPI_ID
    # column was stale and is gone, and the map is what the shards are addressed by.
    monkeypatch.setattr(loops, "LOOKUP_DIR", missing)
    monkeypatch.setattr(loops, "_BIN_TABLES", {})
    monkeypatch.setattr(loops, "_ID_TO_ATLAS", None)

    with pytest.raises(RuntimeError, match="Bin table missing"):
        loops._bin_table("10kbp")

    with pytest.raises(RuntimeError, match="ChromAPI_ID map missing"):
        loops._id_to_atlas()


def test_loops_id_map_matches_the_lookup_table(tmp_path, monkeypatch):
    """The worker's reverse map must be the inverse of the map the API addresses with.

    services/loops.py used to build this from the master's ChromAPI_ID column, which
    disagreed with lookup_tables/AtlasID_to_chromAPI.json for all 1040 release-2 samples.
    Both directions of the same export job now come from the one file — tasks.py takes
    AtlasID -> ChromAPI_ID from state.SAMPLE_TO_ID, and this is its inverse.
    """
    import services.loops as loops

    lookups = tmp_path / "lookup_tables"
    lookups.mkdir(parents=True)
    (lookups / "AtlasID_to_chromAPI.json").write_text(json.dumps({"SCA1": 1400, "SCA2": 0}))
    monkeypatch.setattr(loops, "LOOKUP_DIR", lookups)
    monkeypatch.setattr(loops, "_ID_TO_ATLAS", None)

    assert loops._id_to_atlas() == {1400: "SCA1", 0: "SCA2"}


# ---------------------------------------------------------------------------
# ChromAPI_ID map / contact table agreement
# ---------------------------------------------------------------------------
#
# The contact table stores rows under ChromAPI_ID, so the table (with its sample lookup),
# the master and lookup_tables/AtlasID_to_chromAPI.json are swapped together at a release
# cutover. Getting it wrong never raises on its own — one sample's contacts would come back
# under another sample's name — so state.load() refuses to start instead.

def _write_contact_table(root, rows, lookup):
    """A tiny contact table (100kbp / chr22) and its sample lookup, as the release build writes them.

    rows:   [(ChromAPI_ID, lineage, grp)]   one contact row each, in the table
    lookup: [(ChromAPI_ID, AtlasID, lineage, grp)]
    """
    from deltalake import write_deltalake
    table = root / "pq_db_ice"
    write_deltalake(str(table), pl.DataFrame({
        "ChromAPI_ID": pl.Series([r[0] for r in rows], dtype=pl.Int32),
        "BinID1": pl.Series([0] * len(rows), dtype=pl.Int32),
        "BinID2": pl.Series([1] * len(rows), dtype=pl.Int32),
        "dist": pl.Series([1] * len(rows), dtype=pl.Int32),
        "raw_count": pl.Series([3.0] * len(rows), dtype=pl.Float32),
        "balanced": pl.Series([1.0] * len(rows), dtype=pl.Float32),
        "oe": pl.Series([0.5] * len(rows), dtype=pl.Float32),
        "grp": pl.Series([r[2] for r in rows], dtype=pl.Int16),
        "resolution": ["100kbp"] * len(rows),
        "chrom": ["chr22"] * len(rows),
        "lineage": [r[1] for r in rows],
    }).to_arrow(), partition_by=["resolution", "chrom", "lineage"])
    lookup_path = root / "pq_db_ice_sample_blocks.parquet"
    pl.DataFrame({"ChromAPI_ID": pl.Series([l[0] for l in lookup], dtype=pl.Int32),
                  "AtlasID": [l[1] for l in lookup], "lineage": [l[2] for l in lookup],
                  "grp": pl.Series([l[3] for l in lookup], dtype=pl.Int16)}).write_parquet(lookup_path)
    return table, lookup_path


def _point_at(monkeypatch, table, lookup_path):
    import config
    from services import contacts
    monkeypatch.setattr(config, "CONTACTS_DB", table)
    monkeypatch.setattr(config, "CONTACTS_SAMPLES", str(lookup_path))
    contacts.reset()


def test_load_survives_without_a_contact_database(loaded_state):
    """Dataless is not a mismatch — the whole suite (and CI) runs with no contact table.

    An unreadable table means the check could not run, which says nothing about whether
    the map is right. Only a table that was read and disagreed is evidence.
    """
    s = loaded_state(with_mcool_table=True)

    assert s.SAMPLE_TO_ID == {"SCA1": 0, "SCA2": 1}


def test_load_refuses_a_table_that_disagrees_with_its_lookup(tmp_path, monkeypatch, restored_state):
    """The lookup files SCA1 and SCA2 under lineage 'a', but the table only holds SCA1 there."""
    paths = _write_fixture_root(tmp_path / "data", with_mcool_table=True)
    for name, value in paths.items():
        monkeypatch.setattr(state_module, name, value)
    _point_at(monkeypatch, *_write_contact_table(
        tmp_path, rows=[(0, "a", 3)], lookup=[(0, "SCA1", "a", 3), (1, "SCA2", "a", 3)]))

    with pytest.raises(RuntimeError) as excinfo:
        state.load()

    assert "1 only in the lookup" in str(excinfo.value)


def test_load_refuses_a_lookup_that_disagrees_with_the_id_map(tmp_path, monkeypatch, restored_state):
    """The id map says SCA2 -> 1; a lookup claiming SCA2 -> 7 would serve the wrong rows."""
    paths = _write_fixture_root(tmp_path / "data", with_mcool_table=True)
    for name, value in paths.items():
        monkeypatch.setattr(state_module, name, value)
    _point_at(monkeypatch, *_write_contact_table(
        tmp_path, rows=[(0, "a", 3), (7, "a", 3)], lookup=[(0, "SCA1", "a", 3), (7, "SCA2", "a", 3)]))

    with pytest.raises(RuntimeError) as excinfo:
        state.load()

    assert "different ChromAPI_ID in the contact lookup" in str(excinfo.value)


def test_load_accepts_a_table_that_matches(tmp_path, monkeypatch, restored_state):
    paths = _write_fixture_root(tmp_path / "data", with_mcool_table=True)
    for name, value in paths.items():
        monkeypatch.setattr(state_module, name, value)
    _point_at(monkeypatch, *_write_contact_table(
        tmp_path, rows=[(0, "a", 3), (1, "b", 5)], lookup=[(0, "SCA1", "a", 3), (1, "SCA2", "b", 5)]))

    state.load()

    assert state.SAMPLE_TO_ID == {"SCA1": 0, "SCA2": 1}
    assert state.ID_TO_LINEAGE == {0: "a", 1: "b"} and state.ID_TO_GRP == {0: 3, 1: 5}


def test_load_refuses_a_master_sample_with_no_chromapi_id(tmp_path, monkeypatch):
    paths = _write_fixture_root(tmp_path / "data", with_mcool_table=True)
    (paths["LOOKUP_DIR"] / "AtlasID_to_chromAPI.json").write_text(json.dumps({"SCA1": 0}))
    for name, value in paths.items():
        monkeypatch.setattr(state_module, name, value)

    with pytest.raises(RuntimeError, match="have no ChromAPI_ID"):
        state.load()


def test_load_refuses_two_samples_sharing_a_chromapi_id(tmp_path, monkeypatch):
    """Inverting SAMPLE_TO_ID hides a collision — one sample silently takes the other's."""
    paths = _write_fixture_root(tmp_path / "data", with_mcool_table=True)
    (paths["LOOKUP_DIR"] / "AtlasID_to_chromAPI.json").write_text(
        json.dumps({"SCA1": 0, "SCA2": 0})
    )
    for name, value in paths.items():
        monkeypatch.setattr(state_module, name, value)

    with pytest.raises(RuntimeError) as excinfo:
        state.load()

    assert "assigned to more than one sample" in str(excinfo.value)
    assert "0 -> SCA1 / SCA2" in str(excinfo.value)


# ---------------------------------------------------------------------------
# HiGlass tileset uids
# ---------------------------------------------------------------------------

def test_higlass_uids_are_derived_from_the_atlas_id(loaded_state):
    """Release 2's uids are computed, so the table is an override rather than the source.

    The scheme has to stay byte-identical to uid_for() in scripts/utils/build_higlass_db.py
    — that is what named the tilesets in the HiGlass sqlite, and a drift here would send
    the viewer to uids that do not exist.
    """
    s = loaded_state(with_mcool_table=True)

    assert s._derive_higlass_uid("m", "SCA00001") == "hv2m_SCA00001_1a3226db"
    assert s._derive_higlass_uid("s", "SCA00001") == "hv2s_SCA00001_e36c7167"


def test_a_uuid_table_overrides_the_derived_uids(loaded_state):
    """Release 1's slugids are not derivable, so a table value wins where there is one."""
    s = loaded_state(with_mcool_table=True)

    row = s.M_main.filter(pl.col("AtlasID") == "SCA1")
    assert row["mcool_UUID"].item() == "uuid-a"
    assert row["subcomp_UUID"].item() == "uuid-b"


def test_load_derives_uids_when_the_uuid_table_is_gone(tmp_path, monkeypatch, restored_state):
    """The end state: once release 1 retires, the file can simply be deleted."""
    paths = _write_fixture_root(tmp_path / "data", with_mcool_table=True)
    paths["META_HIGLASS_UUIDS"].unlink()
    for name, value in paths.items():
        monkeypatch.setattr(state_module, name, value)

    state.load()

    row = state.M_main.filter(pl.col("AtlasID") == "SCA1")
    assert row["mcool_UUID"].item() == state._derive_higlass_uid("m", "SCA1")
    assert row["subcomp_UUID"].item() == state._derive_higlass_uid("s", "SCA1")


def test_uuid_table_rows_for_unknown_samples_do_not_add_rows(loaded_state, tmp_path):
    """A left join, not an inner or outer one — the master decides the sample set."""
    s = loaded_state(with_mcool_table=True)

    assert s.M_main.height == 2
    assert s.M_main["AtlasID"].to_list() == ["SCA1", "SCA2"]


# ---------------------------------------------------------------------------
# ChromAPI_ID comes from the id map, not the master
# ---------------------------------------------------------------------------

def test_master_chromapi_id_is_overwritten_from_the_id_map(tmp_path, monkeypatch, restored_state):
    """The master ships a ChromAPI_ID column, and in release 2 it was stale.

    It held a sequential 0..1041 numbering while the shards are addressed by the id map's
    lineage-ordered 0..4400. Every service that names a sample joins metadata onto
    contacts on this column, so two numberings that overlap in range but mean different
    things do not fail the join — they match the wrong row. Asking for four samples
    returned three other samples' names, and 772 of 1040 had a real id inside the stale
    column's range.

    So the id map wins, always, and the master's own value is inert.
    """
    paths = _write_fixture_root(tmp_path / "data", with_mcool_table=True)
    # SCA1/SCA2 map to 7 and 9; the master will claim 0 and 1.
    (paths["LOOKUP_DIR"] / "AtlasID_to_chromAPI.json").write_text(
        json.dumps({"SCA1": 7, "SCA2": 9})
    )
    paths["META_MASTER"].write_text(
        "AtlasID,AtlasCellType,QCScore,ChromAPI_ID\nSCA1,GM12878,1.5,0\nSCA2,HeLa,,1\n"
    )
    for name, value in paths.items():
        monkeypatch.setattr(state_module, name, value)

    state.load()

    assert state.M_main["ChromAPI_ID"].to_list() == [7, 9], "master's stale ids were used"
    assert state._stale_chromapi_ids == 2


def test_a_master_whose_ids_already_agree_reports_no_drift(tmp_path, monkeypatch, restored_state):
    paths = _write_fixture_root(tmp_path / "data", with_mcool_table=True)
    paths["META_MASTER"].write_text(
        "AtlasID,AtlasCellType,QCScore,ChromAPI_ID\nSCA1,GM12878,1.5,0\nSCA2,HeLa,,1\n"
    )
    for name, value in paths.items():
        monkeypatch.setattr(state_module, name, value)

    state.load()

    assert state.M_main["ChromAPI_ID"].to_list() == [0, 1]
    assert state._stale_chromapi_ids == 0


# --- the query chromosome set -----------------------------------------------------
# config.QUERY_CHROMOSOMES is what validate_query_chrom() turns into a 400 on every
# request, so load() checks it against the bin tables it actually serves.

def test_load_refuses_a_bin_table_with_an_unlisted_chromosome(tmp_path, monkeypatch, restored_state):
    """A bin table carrying chrY means the exclusion was never applied to that release —
    the API would then 400 a chromosome its own tables hold. Boot must fail, naming it."""
    paths = _write_fixture_root(tmp_path / "data", with_mcool_table=False)
    Path(paths["BIN_TABLES_PATHS"]["50kbp"]).write_text(_bin_table_text(extra_chroms=("chrY",)))
    for name, value in paths.items():
        monkeypatch.setattr(state_module, name, value)

    with pytest.raises(RuntimeError) as exc:
        state.load()
    message = str(exc.value)
    assert "50kbp" in message
    assert "chrY" in message


def test_load_refuses_a_bin_table_missing_a_listed_chromosome(tmp_path, monkeypatch, restored_state):
    paths = _write_fixture_root(tmp_path / "data", with_mcool_table=False)
    text = _bin_table_text()
    Path(paths["BIN_TABLES_PATHS"]["10kbp"]).write_text(
        "\n".join(l for l in text.splitlines() if "\tchrX\t" not in l) + "\n"
    )
    for name, value in paths.items():
        monkeypatch.setattr(state_module, name, value)

    with pytest.raises(RuntimeError) as exc:
        state.load()
    assert "10kbp" in str(exc.value)
    assert "chrX" in str(exc.value)
