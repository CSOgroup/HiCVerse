# app/state.py
"""
Load data in memory on app startup and provide it to endpoints.
"""
# app/state.py
"""
Load small static tables into memory on app startup.
"""
import polars as pl

from config import BIN_TABLES_PATHS, META_MASTER, MCOOL_FILE_ATT, META_HIGLASS

class AppState:
    def __init__(self):
        self.M_main: pl.DataFrame | None = None
        self.FILE_ATT: pl.DataFrame | None = None
        self.BIN_TABLES: dict[str, pl.DataFrame] = {}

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
            pl.read_csv(META_HIGLASS, separator="\t"),
            on="AtlasID",
            how="left"
        )

        self.FILE_ATT = pl.read_csv(MCOOL_FILE_ATT, separator="\t")

        self.BIN_TABLES = {
            res: pl.read_csv(
                path,
                separator="\t",
                has_header=False,
                new_columns=["BinID", "chrom", "start", "end"],
            )
            for res, path in BIN_TABLES_PATHS.items()
        }


state = AppState()

def get_app_state() -> AppState:
    return state
