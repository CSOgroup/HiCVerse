# app/state.py
# app/state.py
"""
Load small static tables into memory on app startup.
"""

import json
import logging
from pathlib import Path

import polars as pl

from config import (
    BIN_TABLES_PATHS,
    META_MASTER,
    MCOOL_FILE_ATT,
    META_HIGLASS_UUIDS,
    LOOKUP_DIR,
)

logger = logging.getLogger(__name__)


class AppState:
    def __init__(self):
        self.M_main: pl.DataFrame | None = None
        self.FILE_ATT: pl.DataFrame | None = None
        self.BIN_TABLES: dict[str, pl.DataFrame] = {}

        # Lookup tables
        self.PROM_TO_CHROM: dict = {}
        self.PROM_LOOKUP: dict = {}
        self.SAMPLE_TO_ID: dict = {}
        self.ID_TO_SAMPLE: dict = {}
        self.L1INTACT_LOOKUP: dict = {}

        # Frontend helpers
        self.PROMOTER_GENES: list[str] = []

    def load(self):
        self.M_main = (
            pl.read_csv(META_MASTER)
            .with_columns(
                pl.col(pl.String).str.replace_all(r"[\n\r]+", " ")
            )
            .with_columns(
                pl.col(pl.Float64).fill_null(0)
            )
        ).join(
            pl.read_csv(META_HIGLASS_UUIDS, separator="\t").select(["AtlasID", "mcool_UUID", "subcomp_UUID"]),
            on="AtlasID",
            how="left"
        )

        # Optional: nothing reads FILE_ATT today, so a missing/moved file must not take
        # the whole app down at startup (it did — a relocated table 500'd every endpoint,
        # including the ones that never touch it). Warn and carry on.
        if Path(MCOOL_FILE_ATT).exists():
            self.FILE_ATT = pl.read_csv(
                MCOOL_FILE_ATT,
                separator="\t"
            )
        else:
            # Explicitly clear, not just skip: load() can run more than once (see
            # ensure_state_loaded()), and a stale frame from an earlier load would be
            # worse than None.
            self.FILE_ATT = None
            logger.warning(
                "mcool file-attribute table not found at %s — FILE_ATT stays None. "
                "Set MCOOL_FILE_ATT if it has moved.",
                MCOOL_FILE_ATT,
            )

        self.BIN_TABLES = {
            res: pl.read_csv(
                path,
                separator="\t",
                has_header=False,
                new_columns=["BinID", "chrom", "start", "end"],
            )
            for res, path in BIN_TABLES_PATHS.items()
        }

        # Lookup tables
        with open(
            LOOKUP_DIR / "chr_to_prom.json",
            encoding="utf-8"
        ) as f:
            self.PROM_TO_CHROM = json.load(f)

        with open(
            LOOKUP_DIR / "promoter_lookup_10kbp.json",
            encoding="utf-8"
        ) as f:
            self.PROM_LOOKUP = json.load(f)

        with open(
            LOOKUP_DIR / "AtlasID_to_chromAPI.json",
            encoding="utf-8"
        ) as f:
            self.SAMPLE_TO_ID = json.load(f)

        self.ID_TO_SAMPLE = {
            v: k for k, v in self.SAMPLE_TO_ID.items()
        }
        
        with open(
                LOOKUP_DIR / "l1CHARITEintact_lookup_10kbp.json",
                encoding="utf-8"        
        ) as f:
                self.L1INTACT_LOOKUP = json.load(f)
                
        # Frontend autocomplete
        self.PROMOTER_GENES = sorted(
            self.PROM_LOOKUP.keys()
        )


state = AppState()


def get_app_state() -> AppState:
    return state
