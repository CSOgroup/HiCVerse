"""
Encoded table responses: one place that turns a Polars result into HTTP bytes, cached as bytes.

Why: large region / pixel answers were built as Python dicts (`to_dicts()`), cached as JSON, parsed
back on every cache hit and re-encoded by FastAPI's generic encoder. For a 1 Mb x 50-sample slice at
10 kb that is 52 MB of JSON, ~1.4 s to encode and ~3 s even from the cache. Here the frame is encoded
once by Polars / Arrow and the finished bytes are what Redis stores, so a hit is a byte copy.

Outputs (query parameter `output`):
  json      list of records, exactly the fields and order the endpoint always returned (default)
  columnar  {"column": [values], ...} — about half the bytes of `json`; easy in JavaScript
  ndjson    one JSON record per line (streamable; same size as `json`)
  arrow     Arrow IPC stream, zstd-compressed (pyarrow / polars / R arrow read it directly)
  parquet   Parquet, zstd
`columns=lean` drops what the bin table already gives (chrom1/2, end1/2, band_id, band_bucket) and
sends balanced / oe as float32, their precision in the contact table. Measured on the slice above:
json 57.9 MB, columnar lean 19.9 MB, arrow lean 2.7 MB (22 ms to encode).
"""
from __future__ import annotations

import inspect
import io
import logging
from typing import Awaitable, Callable, Literal

import polars as pl
import pyarrow as pa
import pyarrow.ipc as ipc
from fastapi import Response

from config import CACHE_ENABLED, CACHE_TTL_DEFAULT
from core.cache import cache_hits_total, cache_misses_total
from core.redis_client import get_cache_redis

logger = logging.getLogger(__name__)

Output = Literal["json", "columnar", "ndjson", "arrow", "parquet"]
Columns = Literal["full", "lean"]

MEDIA_TYPES: dict[str, str] = {
    "json": "application/json",
    "columnar": "application/json",
    "ndjson": "application/x-ndjson",
    "arrow": "application/vnd.apache.arrow.stream",
    "parquet": "application/vnd.apache.parquet",
}
FILE_EXT = {"arrow": "arrow", "parquet": "parquet", "ndjson": "ndjson"}

# Cell budgets (rows an answer may hold), the OOM guard for per-pixel endpoints: 1,040 samples x a
# 200-bin square is ~21 M rows, tens of GB as Python dicts. Text outputs are capped lower than Arrow /
# Parquet, which stay columnar and compressed end to end.
import os as _os
MAX_TEXT_CELLS = int(_os.environ.get("MAX_TEXT_CELLS") or 5_000_000)
MAX_BINARY_CELLS = int(_os.environ.get("MAX_BINARY_CELLS") or 25_000_000)
MAX_NEIGHBORHOOD_CELLS = int(_os.environ.get("MAX_NEIGHBORHOOD_CELLS") or 2_000_000)
HEAVY_NEIGHBORHOOD_CELLS = 200_000


def check_cells(cells: int, output: str) -> None:
    """413 with a pointer to the binary outputs when an answer would be too large."""
    from fastapi import HTTPException
    limit = MAX_BINARY_CELLS if output in ("arrow", "parquet") else MAX_TEXT_CELLS
    if cells > limit:
        hint = "" if output in ("arrow", "parquet") else (
            f" Use output=arrow or output=parquet (up to {MAX_BINARY_CELLS:,} cells, ~20x smaller),")
        raise HTTPException(413, f"Answer would hold ~{cells:,} pixels (limit {limit:,} for output={output}).{hint}"
                                 " or narrow the region / sample set.")

# Derivable from BinID + the release bin table (and dist), so a lean answer leaves them out.
LEAN_DROP = ("chrom1", "chrom2", "end1", "end2", "band_id", "band_bucket")
LEAN_FLOAT32 = ("balanced", "oe")


def lean(df: pl.DataFrame) -> pl.DataFrame:
    df = df.drop([c for c in LEAN_DROP if c in df.columns])
    return df.with_columns([pl.col(c).cast(pl.Float32) for c in LEAN_FLOAT32 if c in df.columns])


def encode(df: pl.DataFrame, output: Output = "json", columns: Columns = "full") -> bytes:
    """Encode a result frame; column order is preserved for every output."""
    if columns == "lean":
        df = lean(df)
    if output == "json":
        return df.write_json().encode()
    if output == "columnar":
        # {"col": [..]}: Polars' own JSON writer on a one-row frame of lists keeps types exact.
        return df.select([pl.col(c).implode() for c in df.columns]).write_ndjson().strip().encode()
    if output == "ndjson":
        return df.write_ndjson().encode()
    # One contiguous chunk: Arrow writes a record batch (header + compression frame) per chunk, so a
    # frame assembled from many small pieces (concat, streaming collect) otherwise balloons.
    table = df.rechunk().to_arrow()
    sink = io.BytesIO()
    if output == "arrow":
        with ipc.new_stream(sink, table.schema, options=ipc.IpcWriteOptions(compression="zstd")) as w:
            w.write_table(table)
    elif output == "parquet":
        import pyarrow.parquet as pq
        pq.write_table(table, sink, compression="zstd")
    else:
        raise ValueError(f"unknown output {output!r}")
    return sink.getvalue()


def make_response(payload: bytes, output: Output, filename: str | None = None) -> Response:
    headers = {}
    if filename and output in FILE_EXT:
        headers["Content-Disposition"] = f'attachment; filename="{filename}.{FILE_EXT[output]}"'
    return Response(content=payload, media_type=MEDIA_TYPES[output], headers=headers)


async def cached_frame_response(
    key: str,
    compute: Callable[[], Awaitable[pl.DataFrame | None] | pl.DataFrame | None],
    output: Output = "json",
    columns: Columns = "full",
    ttl: int = CACHE_TTL_DEFAULT,
    filename: str | None = None,
) -> Response:
    """Cache the ENCODED answer under key+output+columns; compute (and encode) only on a miss.

    `compute` returns a Polars frame; it may raise HTTPException (e.g. 404 on empty) as before.
    The cache is checked before compute, so a hit never takes a query slot. Redis errors degrade
    to a miss, never to a failed request.
    """
    endpoint = key.split(":", 4)[3] if key.count(":") >= 4 else "unknown"
    full_key = f"{key}:{output}:{columns}"
    if CACHE_ENABLED:
        try:
            hit = await get_cache_redis().get(full_key)
        except Exception as e:  # noqa: BLE001
            logger.warning("cache get failed (%s); serving uncached", e)
            hit = None
        if hit is not None:
            cache_hits_total.labels(endpoint).inc()
            return make_response(hit, output, filename)
        cache_misses_total.labels(endpoint).inc()

    df = compute()
    if inspect.isawaitable(df):
        df = await df
    payload = encode(df, output, columns)

    if CACHE_ENABLED:
        try:
            await get_cache_redis().set(full_key, payload, ex=ttl)
        except Exception as e:  # noqa: BLE001
            logger.warning("cache set failed (%s); continuing", e)
    return make_response(payload, output, filename)
