"""
Controlled vocabulary for sample metadata.

hicVerse has no formal ontology — the "allowed values" for each categorical field
are simply the distinct values already present in the master table. This module
exposes that as a vocabulary and provides deterministic snapping so an AI-completed
value is either mapped onto an existing term or explicitly flagged as novel. This is
the first real validation layer in the stack, so keep it conservative: snap only on a
confident match, never invent.
"""
import polars as pl

from models.submission import CATEGORICAL_FIELDS
from services.metadata import get_maps_df

# Built once per process (the atlas is static for a run) and memoised.
_VOCAB_CACHE: dict[str, list[str]] | None = None


def get_vocabulary() -> dict[str, list[str]]:
    """Return {field: sorted distinct non-empty values} for each categorical field."""
    global _VOCAB_CACHE
    if _VOCAB_CACHE is not None:
        return _VOCAB_CACHE

    df = get_maps_df()
    vocab: dict[str, list[str]] = {}
    for field in CATEGORICAL_FIELDS:
        if field not in df.columns:
            vocab[field] = []
            continue
        values = (
            df.select(pl.col(field).cast(pl.Utf8))
            .to_series()
            .drop_nulls()
            .to_list()
        )
        uniq = sorted({v.strip() for v in values if v and v.strip()})
        vocab[field] = uniq

    _VOCAB_CACHE = vocab
    return vocab


def _norm(s: str) -> str:
    return s.strip().casefold()


def _parts(s: str) -> set[str]:
    """Split a '+'-composite term into its normalised components."""
    return {_norm(p) for p in s.split("+") if p.strip()}


def snap_to_vocab(field: str, value: str) -> tuple[str, str]:
    """Map a value onto an allowed vocabulary term.

    Returns (snapped_value, source) where source is:
      - "vocab": matched an existing allowed value (exact or confidently normalised)
      - "novel": no confident match; the raw value is kept and flagged for review
    Free-text (non-categorical) fields are passed through unchanged as "novel"-free
    input, so callers should only snap categorical fields.
    """
    value = (value or "").strip()
    if not value:
        return "", "novel"

    allowed = get_vocabulary().get(field, [])
    if not allowed:
        return value, "novel"

    # 1. Exact match.
    if value in allowed:
        return value, "vocab"

    # 2. Case-insensitive match → snap to the canonical casing.
    by_norm = {_norm(a): a for a in allowed}
    if _norm(value) in by_norm:
        return by_norm[_norm(value)], "vocab"

    # 3. '+'-composite match, order-insensitive (e.g. "Neural+Glial" -> "Glial+Neural").
    vparts = _parts(value)
    if len(vparts) > 1:
        for a in allowed:
            if _parts(a) == vparts:
                return a, "vocab"

    # No confident match — keep the raw value but flag it.
    return value, "novel"
