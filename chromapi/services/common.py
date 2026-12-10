import random
import re
from pathlib import Path
from typing import Any, Iterable

import polars as pl
from fastapi import HTTPException

from config import EXCLUDED_CHROMOSOMES, MAX_PIXEL_QUERY_SIZE, QUERY_CHROMOSOMES
from state import state

# Same cap as a pixel query: the whole atlas by default (config.MAX_PIXEL_QUERY_SIZE).
MAX_GROUP_SAMPLES = MAX_PIXEL_QUERY_SIZE

# Metadata columns a cohort can be selected by (exact match). Assay is offered by
# /metadata/filter; the group endpoints use the others.
FILTER_COLUMNS = ("AtlasCellLineage", "AtlasCellType", "AtlasTissue", "DiseaseType",
                  "CancerType", "AtlasSampleType", "Assay")
# column -> (the table it was computed from, its values). Checked by identity, so a reloaded
# table (new release, test fixture) is never answered from the previous one's vocabulary.
_VOCAB: dict[str, tuple[Any, frozenset[str]]] = {}
_MAX_LISTED = 60


def filter_vocabulary(column: str) -> frozenset[str]:
    """The values a metadata column takes in the loaded table (cached per table object)."""
    df = state.M_main
    if df is None or column not in df.columns:
        return frozenset()
    cached = _VOCAB.get(column)
    if cached is None or cached[0] is not df:
        vocab = frozenset(str(v) for v in df[column].drop_nulls().unique().to_list() if str(v) != "")
        _VOCAB[column] = (df, vocab)
        return vocab
    return cached[1]


def check_filter_value(column: str, value: str) -> None:
    """400 for a value the column never takes, listing the valid ones.

    An unknown value used to return an empty cohort (or a 404 further down) that looks
    like "no data" rather than "typo". The vocabulary is the loaded table itself, so the
    check costs a set lookup.
    """
    vocab = filter_vocabulary(column)
    if not vocab or value in vocab:
        return
    near = sorted(v for v in vocab if v.lower() == value.lower())
    hint = f" Did you mean {near[0]!r}? Values are case-sensitive." if near else ""
    listed = sorted(vocab)
    more = f", … ({len(listed) - _MAX_LISTED} more)" if len(listed) > _MAX_LISTED else ""
    raise HTTPException(
        400,
        f"Unknown value {value!r} for {column}.{hint} Valid values: "
        f"{', '.join(listed[:_MAX_LISTED])}{more}.",
    )


def filter_group_samples(
    AtlasCellLineage: str | None = None,
    AtlasCellType: str | None = None,
    AtlasTissue: str | None = None,
    DiseaseType: str | None = None,
    CancerType: str | None = None,
    AtlasSampleType: str | None = None,
    min_cis_contacts: float | None = None,
    max_samples: int | None = MAX_GROUP_SAMPLES,
) -> list[str]:
    """Return AtlasIDs matching the given metadata filters.

    Single source of truth for metadata → AtlasID filtering across all routers.

    `max_samples` caps the result via a random down-sample (the region/compartment
    "group" endpoints pass the default MAX_GROUP_SAMPLES). Callers that rely on their
    own downstream caps (promoter / transposable, bounded by MAX_PIXEL_QUERY_SIZE /
    MAX_HEATMAP_CELLS) pass ``max_samples=None`` to get the full matched set.

    `min_cis_contacts` drops samples whose total cis contact count falls below the
    threshold — a sequencing-depth floor, so a shallow sample does not carry the same
    weight in a group aggregate as a deep one. It is applied *before* the down-sample
    on purpose: filtering afterwards would be filtering a random subset that had
    already been chosen, so the threshold could not influence which samples survive,
    which is the entire point of setting one.

    Note that `state.load()` fills nulls in float columns with 0, so a sample with no
    recorded depth reads as 0 and is excluded by any positive threshold. That is the
    intended reading — unknown depth is not evidence of sufficient depth — but it does
    mean a threshold of 0 and no threshold at all are not the same query.
    """
    if state.M_main is None:
        raise HTTPException(500, "Metadata is not loaded")

    df = state.M_main

    for column, value in (("AtlasSampleType", AtlasSampleType), ("AtlasCellLineage", AtlasCellLineage),
                          ("AtlasCellType", AtlasCellType), ("DiseaseType", DiseaseType),
                          ("CancerType", CancerType), ("AtlasTissue", AtlasTissue)):
        if value:
            check_filter_value(column, value)

    if AtlasSampleType:
        df = df.filter(pl.col("AtlasSampleType") == AtlasSampleType)
    if AtlasCellLineage:
        df = df.filter(pl.col("AtlasCellLineage") == AtlasCellLineage)
    if AtlasCellType:
        df = df.filter(pl.col("AtlasCellType") == AtlasCellType)
    if DiseaseType:
        df = df.filter(pl.col("DiseaseType") == DiseaseType)
    if CancerType:
        df = df.filter(pl.col("CancerType") == CancerType)
    if AtlasTissue and "AtlasTissue" in df.columns:
        df = df.filter(pl.col("AtlasTissue") == AtlasTissue)

    if min_cis_contacts is not None and min_cis_contacts > 0:
        if "total_cis_contacts" not in df.columns:
            raise HTTPException(
                500,
                "Metadata does not contain total_cis_contacts, so a cis-depth "
                "threshold cannot be applied",
            )
        df = df.filter(pl.col("total_cis_contacts") >= min_cis_contacts)

    if "AtlasID" not in df.columns:
        raise HTTPException(500, "Metadata does not contain AtlasID")

    samples = df["AtlasID"].drop_nulls().unique().to_list()
    if max_samples is not None and len(samples) > max_samples:
        samples = random.sample(samples, max_samples)
    return samples


def ensure_state_loaded() -> None:
    if state.M_main is None or not state.BIN_TABLES:
        state.load()


def ensure_metadata_loaded() -> None:
    if state.M_main is None or not state.BIN_TABLES or not state.SAMPLE_TO_ID:
        state.load()


def join_uri(base: Any, *parts: str) -> Any:
    """Join URI or path components for both S3 and local paths."""
    base_str = str(base)
    if base_str.startswith("s3://"):
        if not parts:
            return base_str
        return base_str.rstrip("/") + "/" + "/".join(str(p).strip("/") for p in parts)
    result = Path(base)
    for p in parts:
        result = result / str(p)
    return result


def parse_samples(samples: str | Iterable[str]) -> list[str]:
    if isinstance(samples, str):
        return [s.strip() for s in samples.split(",") if s.strip()]
    return [str(s).strip() for s in samples if str(s).strip()]


def parse_allowed_columns(
    values: str | Iterable[str] | None,
    allowed: Iterable[str],
    default: list[str],
    field_name: str = "columns",
) -> list[str]:
    if values is None:
        return list(default)
    if isinstance(values, str):
        cols = [v.strip() for v in values.split(",") if v.strip()]
    else:
        cols = [str(v).strip() for v in values if str(v).strip()]
    allowed_set = set(allowed)
    invalid = sorted(set(cols) - allowed_set)
    if invalid:
        raise HTTPException(
            400,
            f"Unsupported {field_name}: {', '.join(invalid)}. "
            f"Allowed: {', '.join(sorted(allowed_set))}",
        )
    return cols


def validate_max_bin_distance(max_bin_distance: int) -> int:
    """Return `max_bin_distance`, or raise 400 if it is negative.

    The request models already bound it (ge=0), but the services are also called from the
    Celery worker, which builds its arguments in Python rather than through FastAPI.
    """
    if max_bin_distance < 0:
        raise HTTPException(400, "max_bin_distance must be >= 0")
    return max_bin_distance


def get_band_ids_for_distance(max_bin_distance: int) -> list[int]:
    return list(range(validate_max_bin_distance(max_bin_distance) + 1))


# Diagonal-band buckets, derived from `dist`. Release 1's shards carry them as stored
# columns; release 2's do not — merge_to_pq.py stopped writing them, since they are a
# pure function of a column that is already there.
#
# Reading them was never safe anyway. The divisor is not recorded in the file: release 1's
# 50kbp plane was written with dist // 5 while every other plane used dist // 10, so a
# query that trusted the stored value was reading two different encodings under one name
# (see the note in region.py's _scan_region_data). Deriving here fixes the divisor in one
# place and makes the same code work against either release's schema.
BAND_ID_BINS = 10
BAND_BUCKET_BINS = 100


def bin_table(resolution: str) -> pl.DataFrame:
    """The canonical bin table for a resolution, from memory.

    Loaded once by state.load() from META_DIR/bin_tables/bins_{res}.tsv. Columns:
    BinID, chrom, start, end.
    """
    ensure_metadata_loaded()
    if resolution not in state.BIN_TABLES:
        raise HTTPException(400, f"Unsupported resolution: {resolution}")
    return state.BIN_TABLES[resolution]


def attach_bin_loci(
    df: pl.DataFrame,
    resolution: str,
    *,
    on: str,
    chrom: str,
    start: str,
    end: str,
) -> pl.DataFrame:
    """Left-join chrom/start/end onto a column of BinIDs, under the given names.

    Every response that names a bin should carry both spellings of it, because a BinID
    alone is not resolvable by the caller. The bin tables are not what an outsider would
    reconstruct: chrY and chrM are absent from all three, so BinIDs are not a formula of the
    genome assembly. (The earlier 50 kb table also trimmed each chromosome's final partial
    bin, which shifted every later chromosome by one more bin -- 22 bins by chrX -- with
    every ID still looking valid; release 2 keeps it at all three resolutions.)

    `on` is not dropped: a caller that wants to join our output back to a BinID-keyed
    analysis needs it, and stripping it is the mirror image of the same problem.
    """
    bins = bin_table(resolution).rename(
        {"BinID": on, "chrom": chrom, "start": start, "end": end}
    )
    return df.join(bins, on=on, how="left")


def band_expressions() -> list[Any]:
    """`band_id` and `band_bucket` as expressions over `dist`.

    Apply after the filter, before any select that names them.
    """
    return [
        (pl.col("dist") // BAND_ID_BINS).cast(pl.Int32).alias("band_id"),
        (pl.col("dist") // BAND_BUCKET_BINS).cast(pl.Int32).alias("band_bucket"),
    ]


# One schema for every contact export (chromosome, region, loops), the chromosome export's:
# the same columns in the same order with the same dtypes, so files from different export
# kinds concatenate and join without casting. Extra columns of one kind (the loop export's
# loopID and stored) go before / after it.
EXPORT_COLUMNS: list[tuple[str, Any]] = [
    ("AtlasID", pl.Utf8),
    ("chrom1", pl.Utf8), ("start1", pl.Int64), ("end1", pl.Int64),
    ("chrom2", pl.Utf8), ("start2", pl.Int64), ("end2", pl.Int64),
    ("BinID1", pl.Int32), ("BinID2", pl.Int32),
    ("dist", pl.Int32), ("band_id", pl.Int32), ("band_bucket", pl.Int32),
    ("raw_count", pl.Int32), ("balanced", pl.Float32), ("oe", pl.Float32),
]


def to_export_schema(df: pl.DataFrame, lead: list[str] = (), tail: list[str] = ()) -> pl.DataFrame:
    """Cast and order a contact frame to EXPORT_COLUMNS (dist / band columns derived when absent).
    Columns outside the schema are dropped unless named in `lead` / `tail`. NaN values become
    null: a masked bin has no value, which is not the same as zero contacts."""
    if "dist" not in df.columns and {"BinID1", "BinID2"} <= set(df.columns):
        df = df.with_columns((pl.col("BinID2") - pl.col("BinID1")).abs().cast(pl.Int32).alias("dist"))
    if "dist" in df.columns and "band_id" not in df.columns:
        df = df.with_columns(band_expressions())
    cols = [(n, t) for n, t in EXPORT_COLUMNS if n in df.columns]
    floats = {"balanced", "oe"}
    exprs = [pl.col(n).cast(t).fill_nan(None) if n in floats else pl.col(n).cast(t) for n, t in cols]
    return df.select([*lead, *exprs, *tail])


# Chromosome names are interpolated into filesystem paths ({SUB_PQ}/{res}/{chrom}.parquet)
# and export file names, so anything that is not a plain chromosome name
# is a path-traversal primitive. Most callers happen to resolve `chrom` against the in-memory
# bin table first and bail out before touching a path, but that is an accident of call order,
# not a guarantee — /compartments passed the raw query value straight through, which made
# `chrom=../../jobs/<id>/pixels` read an arbitrary parquet and return its whole contents.
#
# A regex rather than a bin-table lookup on purpose: it is stateless (usable from the worker
# and from services that run before state.load()), it cannot be weakened by a bin table that
# happens to contain an odd name, and it rejects the two characters that matter — `/` and `.`.
# The `chr` prefix matches how the files are actually named on disk (available_subcomp_samples
# globs `chr*.parquet`).
CHROM_RE = re.compile(r"^chr[0-9A-Za-z]{1,5}$")


def validate_chrom(chrom: str) -> str:
    """Return `chrom` unchanged, or raise 400 if it is not a plain chromosome name.

    Call this before any path is built from a caller-supplied chromosome. This is the
    path-safety check only; whether the chromosome is *queryable* is validate_query_chrom.
    """
    if not isinstance(chrom, str) or not CHROM_RE.fullmatch(chrom):
        raise HTTPException(400, f"Invalid chromosome name: {chrom!r}")
    return chrom


def validate_query_chrom(chrom: str) -> str:
    """validate_chrom, then 400 unless the chromosome is one the query database holds."""
    validate_chrom(chrom)
    if chrom not in QUERY_CHROMOSOMES:
        why = (" — it is not part of the query database"
               if chrom in EXCLUDED_CHROMOSOMES else "")
        raise HTTPException(
            400,
            f"Chromosome {chrom!r} is not queryable{why}. "
            f"Supported: chr1–chr22, chrX (see /bins/chromosomes).",
        )
    return chrom


