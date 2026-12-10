import polars as pl

import config
from state import get_app_state

# Held in M_main because the services join contacts to metadata on it, but never served:
# it is how the backend addresses a shard, it is derived from
# lookup_tables/AtlasID_to_chromAPI.json at load, and a caller that stored one would be
# holding a number that moves whenever the database is rebuilt. AtlasID is the stable
# public identifier.
INTERNAL_COLUMNS = ["ChromAPI_ID"]

# Withheld while the download embargo is on (config.DOWNLOADS_EMBARGO): `clusters` holds the
# compartment clusters of the companion paper (compartments/calder/clusters), unpublished until
# both papers are out. Dropped server side, so no metadata response carries it.
EMBARGOED_COLUMNS = ["clusters"]


def hidden_columns() -> list[str]:
    return INTERNAL_COLUMNS + (EMBARGOED_COLUMNS if config.DOWNLOADS_EMBARGO else [])


def get_maps_df() -> pl.DataFrame:
    state = get_app_state()

    if state.M_main is None:
        raise RuntimeError("Application state not loaded")

    return state.M_main.drop(
        [c for c in hidden_columns() if c in state.M_main.columns]
    )


def list_maps_service() -> list[dict]:
    return get_maps_df().to_dicts()


def fetch_maps_metadata() -> list[dict]:
    return get_maps_df().to_dicts()


def _icontains(column: str, needle: str) -> pl.Expr:
    """Case-insensitive literal substring match.

    The endpoint documents these filters as case-insensitive, but
    `str.contains(literal=True)` is case-*sensitive* — so `?tissue=Blood` returned
    nothing against a "blood" column. Lowercasing both sides restores the
    documented behaviour while keeping literal semantics, so a value containing
    regex metacharacters (e.g. "T-cell (CD4+)") still matches itself.

    `strict=False` keeps null cells falsy instead of raising.
    """
    return pl.col(column).str.to_lowercase().str.contains(
        needle.lower(),
        literal=True,
        strict=False,
    )


def filter_maps_service(
    cell_type: str | None = None,
    tissue: str | None = None,
    assay: str | None = None,
    disease: str | None = None,
    exact: dict[str, str | None] | None = None,
    min_cis_contacts: float | None = None,
) -> list[dict]:
    """Samples matching the filters.

    The short names (cell_type, tissue, assay, disease) keep their original meaning:
    case-insensitive substring matches on AtlasCellType, AtlasTissue, Assay, DiseaseType.
    `exact` holds column-name filters ({"AtlasCellLineage": "Lymphoid", ...}), matched
    exactly, like every other cohort endpoint (services/common.filter_group_samples);
    values are validated there before this runs. `min_cis_contacts` is the same depth
    floor the group endpoints apply.
    """
    df = get_maps_df()

    for column, needle in (
        ("AtlasCellType", cell_type),
        ("AtlasTissue", tissue),
        ("Assay", assay),
        ("DiseaseType", disease),
    ):
        if needle:
            df = df.filter(_icontains(column, needle))

    for column, value in (exact or {}).items():
        if value and column in df.columns:
            df = df.filter(pl.col(column) == value)

    if min_cis_contacts is not None and min_cis_contacts > 0 and "total_cis_contacts" in df.columns:
        df = df.filter(pl.col("total_cis_contacts") >= min_cis_contacts)

    return df.to_dicts()
