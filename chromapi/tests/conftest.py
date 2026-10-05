"""Shared fixtures for the API contract tests.

The whole trick: chromAPI's routers share one global `AppState` singleton
(`from state import state`). We populate that singleton with a tiny synthetic
metadata table so no files are read, then hand back a TestClient *without* the
`with` block — so the app's lifespan (which would call state.load() and read real
parquet/CSV) never runs. Requests still route normally.
"""
import polars as pl
import pytest
from fastapi.testclient import TestClient

from state import state
import main


@pytest.fixture
def client():
    # Minimal metadata: two samples, the columns the filters/queries touch.
    state.M_main = pl.DataFrame({
        "AtlasID":          ["SCA1", "SCA2"],
        # Real column, used to build download filenames (routers/files.py
        # atlas_id_to_entry) — without it any file route raises ColumnNotFound once it
        # is past the API-key gate.
        "AtlasEntry":       ["ENCFF1_GM12878_CellLine_Healthy", "GSM2_HeLa_CellLine_Cancer"],
        "ChromAPI_ID":      [0, 1],
        "AtlasCellType":    ["GM12878", "HeLa"],
        "AtlasCellLineage": ["blood", "cervix"],
        "AtlasSampleType":  ["cell line", "cell line"],
        "AtlasTissue":       ["blood", "cervix"],
        "DiseaseType":      ["healthy", "cancer"],
        "CancerType":       [None, "carcinoma"],
        # Real column (22nd in MasterTable_full_metadata.csv) that /metadata/filter
        # queries. Without it that endpoint raises ColumnNotFound against the fixture.
        # The null is deliberate: it exercises the strict=False path that keeps a
        # missing cell falsy instead of raising mid-filter.
        "Assay":            [None, "Micro-C"],
    })
    # Non-empty so ensure_metadata_loaded()/ensure_state_loaded() skip the real load.
    state.BIN_TABLES = {r: pl.DataFrame({"BinID": [0]}) for r in ("10kbp", "50kbp", "100kbp")}
    state.SAMPLE_TO_ID = {"SCA1": 0, "SCA2": 1}
    state.ID_TO_SAMPLE = {0: "SCA1", 1: "SCA2"}
    state.PROM_LOOKUP = {"GENE1": [0]}
    state.PROMOTER_GENES = ["GENE1", "GENE2"]
    state.L1INTACT_LOOKUP = {"L1_A": [0]}

    return TestClient(main.app)   # no `with` -> lifespan/state.load() is skipped
