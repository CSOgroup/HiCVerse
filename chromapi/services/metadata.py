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


def filter_maps_service(
    cell_type: str | None = None,
    organ: str | None = None,
    assay: str | None = None,
    disease: str | None = None,
) -> list[dict]:

    df = get_maps_df()

    if cell_type:
        df = df.filter(
            pl.col("AtlasCellType").str.contains(
                cell_type,
                literal=True,
                strict=False,
            )
        )

    if organ:
        df = df.filter(
            pl.col("AtlasOrgan").str.contains(
                organ,
                literal=True,
                strict=False,
            )
        )

    if assay:
        df = df.filter(
            pl.col("Assay").str.contains(
                assay,
                literal=True,
                strict=False,
            )
        )

    if disease:
        df = df.filter(
            pl.col("DiseaseType").str.contains(
                disease,
                literal=True,
                strict=False,
            )
        )

    return df.to_dicts()

# import polars as pl
# from functools import lru_cache

# from config import METADATA_FILE


# @lru_cache(maxsize=1)
# def load_maps_df() -> pl.DataFrame:
#     return (
#         pl.read_csv(METADATA_FILE)
#         .with_columns(
#             pl.col(pl.String).str.replace_all(r"[\n\r]+", " ")
#         )
#     )

# def list_maps_service() -> list[dict]:
#     return load_maps_df().to_dicts()


# def fetch_maps_metadata() -> list[dict]:
#     return load_maps_df().to_dicts()


# def filter_maps_service(
#     cell_type: str | None = None,
#     organ: str | None = None,
#     assay: str | None = None,
#     disease: str | None = None,
# ) -> list[dict]:
#     df = load_maps_df()

#     if cell_type:
#         df = df.filter(pl.col("AtlasCellType").str.contains(cell_type, literal=True, strict=False))

#     if organ:
#         df = df.filter(pl.col("AtlasOrgan").str.contains(organ, literal=True, strict=False))

#     if assay:
#         df = df.filter(pl.col("Assay").str.contains(assay, literal=True, strict=False))

#     if disease:
#         df = df.filter(pl.col("DiseaseType").str.contains(disease, literal=True, strict=False))

#     return df.to_dicts()
