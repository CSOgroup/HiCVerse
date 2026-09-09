import polars as pl
from state import get_app_state

def get_maps_df() -> pl.DataFrame:
    state = get_app_state()
    
    if state.M_main is None:
        raise RuntimeError("Application state not loaded")
    
    return state.M_main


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
) -> list[dict]:

    df = get_maps_df()

    for column, needle in (
        ("AtlasCellType", cell_type),
        ("AtlasTissue", tissue),
        ("Assay", assay),
        ("DiseaseType", disease),
    ):
        if needle:
            df = df.filter(_icontains(column, needle))

    return df.to_dicts()
