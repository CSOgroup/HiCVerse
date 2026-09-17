"""
This module provides functions to annotate chromatin loops with bin-level information from a precomputed database.
"""
from pathlib import Path
import gc
import gzip
import shutil
import json
import polars as pl
from fastapi import HTTPException
from typing import Literal

from config import (
    LOOKUP_DIR,
    PQ_DB,
    BIN_TABLES_PATHS,
    USE_S3,
    POLARS_S3_OPTIONS,
)
from services.common import band_expressions, join_uri
SUPPORTED_RESOLUTIONS = {"10kbp"}
BIN_SIZE_BP = {"10kbp": 10_000}

EMPTY_CHUNK_SUMMARY = pl.DataFrame(
    {
        "chrom": [],
        "chunk_id": [],
        "band_id": [],
        "n_loops": [],
        "n_rows_written": [],
        "path": [],
    }
)

# Loaded on first use, not at import. These used to be module-level reads, which made
# `import services.loops` require a populated META_DIR: the module is only imported
# lazily (inside the Celery task body), so a missing or moved metadata file skipped
# state.load()'s pre-flight check entirely and surfaced as a bare FileNotFoundError on
# the worker, mid-job. CI's `import main` smoke test cannot catch it either, because
# nothing imports this module at startup. Deferring the reads keeps import dataless and
# turns a missing file into a message that names the file and the variable to set.
_BIN_TABLES: dict[str, pl.DataFrame] = {}
_ID_TO_ATLAS: dict[int, str] | None = None


def _bin_table(resolution: str) -> pl.DataFrame:
    """Bin table for `resolution`, read once and cached for the process."""
    if resolution not in _BIN_TABLES:
        path = Path(BIN_TABLES_PATHS[resolution])
        if not path.exists():
            raise RuntimeError(
                f"Bin table missing: {path}. Set META_DIR to the tree that holds it."
            )
        _BIN_TABLES[resolution] = pl.read_csv(
            path,
            separator="\t",
            has_header=False,
            new_columns=["BinID", "chrom", "start", "end"],
        ).with_columns(
            pl.col("chrom").cast(pl.Utf8),
            pl.col("BinID").cast(pl.Int32),
            pl.col("start").cast(pl.Int64),
            pl.col("end").cast(pl.Int64),
        )
    return _BIN_TABLES[resolution]


def _id_to_atlas() -> dict[int, str]:
    """ChromAPI_ID -> AtlasID, read once from the id map and cached.

    From lookup_tables/AtlasID_to_chromAPI.json, not from the master: the master used to
    carry a ChromAPI_ID column of its own and it was stale, disagreeing with the map for
    all 1040 release-2 samples. The map is the addressing scheme — the same file
    state.SAMPLE_TO_ID and tasks._resolve_chromapi_ids() use for the forward direction of
    this very job — so the two directions cannot disagree. The master's copy is gone.

    Read here rather than taken from state.BIN_TABLES-style app state for the reason at
    the top of this module: this runs in the Celery worker, where reading the small file
    directly is simpler than depending on app startup order.
    """
    global _ID_TO_ATLAS
    if _ID_TO_ATLAS is None:
        path = Path(LOOKUP_DIR) / "AtlasID_to_chromAPI.json"
        if not path.exists():
            raise RuntimeError(
                f"AtlasID -> ChromAPI_ID map missing: {path}. "
                "Set META_DIR to the tree that holds it."
            )
        with open(path, encoding="utf-8") as f:
            _ID_TO_ATLAS = {int(v): k for k, v in json.load(f).items()}
    return _ID_TO_ATLAS


def validate_resolution(resolution: str) -> None:
    if resolution not in SUPPORTED_RESOLUTIONS:
        raise HTTPException(400, f"Unsupported resolution: {resolution}")


def chrom_group_paths(chrom: str, resolution: str = "10kbp") -> list[str]:
    validate_resolution(resolution)
    chrom_dir = join_uri(PQ_DB, resolution, chrom)
    if USE_S3:
        # Return a glob pattern; Polars scan_parquet accepts wildcards for S3
        return [f"{chrom_dir}/group_*.parquet"]
    chrom_path = Path(str(chrom_dir))
    if not chrom_path.exists():
        return []
    return sorted(str(p) for p in chrom_path.glob("group_*.parquet"))


def normalize_loop_table(
    loops_df: pl.DataFrame,
    chrom: str,
) -> pl.DataFrame:
    required_cols = {"loopID", "chrom1", "start1", "end1", "chrom2", "start2", "end2"}
    missing_cols = required_cols - set(loops_df.columns)
    if missing_cols:
        raise HTTPException(
            400,
            f"Missing required columns: {', '.join(sorted(missing_cols))}",
        )

    loops_df = (
        loops_df.select(
            [
                pl.col("loopID"),
                pl.col("chrom1").cast(pl.Utf8),
                pl.col("start1").cast(pl.Int64),
                pl.col("end1").cast(pl.Int64),
                pl.col("chrom2").cast(pl.Utf8),
                pl.col("start2").cast(pl.Int64),
                pl.col("end2").cast(pl.Int64),
            ]
        )
        .filter(
            (pl.col("chrom1") == chrom)
            & (pl.col("chrom2") == chrom)
            & (pl.col("start1") < pl.col("end1"))
            & (pl.col("start2") < pl.col("end2"))
        )
    )

    return loops_df.unique()


def _get_chrom_bin_info(chrom: str, resolution: str) -> tuple[int, int, int, int]:
    """first_bin, chrom_start, bin_size, last_bin for one chromosome."""
    bins = _bin_table(resolution).filter(pl.col("chrom") == chrom).sort("start")
    if bins.is_empty():
        raise HTTPException(404, f"No bins found for {chrom} at {resolution}")

    first_bin = int(bins[0, "BinID"])
    chrom_start = int(bins[0, "start"])
    last_bin = int(bins["BinID"].max())
    bin_size = BIN_SIZE_BP[resolution]
    return first_bin, chrom_start, bin_size, last_bin


def _resolve_intervals_to_bins_arithmetic(
    loops_df: pl.DataFrame,
    chrom: str,
    resolution: str,
) -> pl.DataFrame:
    first_bin, chrom_start, bin_size, last_bin = _get_chrom_bin_info(chrom, resolution)

    resolved = loops_df.with_columns(
        [
            (((pl.col("start1") - chrom_start) // bin_size) + first_bin)
            .cast(pl.Int32)
            .alias("BinID1"),
            ((((pl.col("end1") - 1) - chrom_start) // bin_size) + first_bin)
            .cast(pl.Int32)
            .alias("BinID1_end"),
            (((pl.col("start2") - chrom_start) // bin_size) + first_bin)
            .cast(pl.Int32)
            .alias("BinID2"),
            ((((pl.col("end2") - 1) - chrom_start) // bin_size) + first_bin)
            .cast(pl.Int32)
            .alias("BinID2_end"),
        ]
    )

    bad = resolved.filter(
        (pl.col("BinID1") != pl.col("BinID1_end"))
        | (pl.col("BinID2") != pl.col("BinID2_end"))
    )
    if not bad.is_empty():
        bad_ids = bad["loopID"].head(10).to_list()
        raise HTTPException(
            400,
            f"Some loops span multiple bins at {resolution}. Example loopIDs: {bad_ids}"
        )

    # The arithmetic above is unbounded: it converts a coordinate to a BinID without
    # checking the coordinate is on `chrom` at all. BinIDs run continuously across the
    # genome, so a position past the end of a chromosome produces a real BinID belonging
    # to the *next* one — chr22:60,000,000 at 10kbp resolves to 288427, which is
    # chrX:9,180,000-9,190,000. The span check above does not catch it (both ends land in
    # the same wrong bin), and the coordinate join later is a left join that happily
    # returns chrX's coordinates. The export then reports a contact on a chromosome the
    # caller never asked about, and nothing raises.
    #
    # A BEDPE from the wrong assembly, or one stray digit, is enough.
    off = resolved.filter(
        (pl.col("BinID1") < first_bin) | (pl.col("BinID1") > last_bin)
        | (pl.col("BinID2") < first_bin) | (pl.col("BinID2") > last_bin)
    )
    if not off.is_empty():
        raise HTTPException(
            400,
            f"{off.height} loop(s) have coordinates outside {chrom} "
            f"(valid at {resolution}: {chrom_start}-{(last_bin - first_bin + 1) * bin_size}). "
            f"Example loopIDs: {off['loopID'].head(10).to_list()}",
        )

    return resolved.select(
        [
            "loopID",
            pl.col("BinID1").cast(pl.Int32),
            pl.col("BinID2").cast(pl.Int32),
        ]
    )


def _prepare_loop_keys(
    loops_df: pl.DataFrame,
    chrom: str,
    resolution: str,
) -> pl.DataFrame:
    resolved_bins = _resolve_intervals_to_bins_arithmetic(
        loops_df=loops_df,
        chrom=chrom,
        resolution=resolution,
    )

    if resolved_bins.is_empty():
        return resolved_bins

    return (
        resolved_bins.with_columns(
            [
                pl.min_horizontal("BinID1", "BinID2").cast(pl.Int32).alias("BinID1n"),
                pl.max_horizontal("BinID1", "BinID2").cast(pl.Int32).alias("BinID2n"),
            ]
        )
        .with_columns(
            [
                (pl.col("BinID2n") - pl.col("BinID1n")).cast(pl.Int32).alias("dist"),
            ]
        )
        # The same expressions the shard side uses, so the join below is on like for
        # like — a divisor that drifted between the two would silently match nothing.
        .with_columns(band_expressions())
        .select(
            [
                "loopID",
                pl.col("BinID1n").alias("BinID1"),
                pl.col("BinID2n").alias("BinID2"),
                "dist",
                "band_id",
                "band_bucket",
            ]
        )
        .unique()
    )


def _get_bin_coords_for_keys(
    resolved_keys: pl.DataFrame,
    resolution: str,
) -> tuple[pl.DataFrame, pl.DataFrame]:
    bins = _bin_table(resolution)
    needed_bins = sorted(
        set(resolved_keys["BinID1"].to_list()) | set(resolved_keys["BinID2"].to_list())
    )

    needed_bin_coords = (
        bins.filter(pl.col("BinID").is_in(needed_bins))
        .select(
            [
                pl.col("BinID").cast(pl.Int32),
                pl.col("chrom").cast(pl.Utf8),
                pl.col("start").cast(pl.Int64),
                pl.col("end").cast(pl.Int64),
            ]
        )
    )

    bin1_coords = needed_bin_coords.rename(
        {
            "BinID": "BinID1",
            "chrom": "chrom1",
            "start": "start1",
            "end": "end1",
        }
    )

    bin2_coords = needed_bin_coords.rename(
        {
            "BinID": "BinID2",
            "chrom": "chrom2",
            "start": "start2",
            "end": "end2",
        }
    )

    return bin1_coords, bin2_coords

def _merge_loop_chunks_to_parquet(
    chunk_dir: str | Path,
    out_path: str | Path,
) -> Path:
    chunk_dir = Path(chunk_dir)
    out_path = Path(out_path)

    files = sorted(chunk_dir.glob("*.parquet"))
    if not files:
        raise ValueError("No chunk parquet files found")

    pl.scan_parquet([str(f) for f in files]).sink_parquet(str(out_path))
    return out_path

def _parquet_to_tsv_gz(
    parquet_path: str | Path,
    tsv_gz_path: str | Path,
) -> Path:
    parquet_path = Path(parquet_path)
    tsv_gz_path = Path(tsv_gz_path)

    tmp_tsv = tsv_gz_path.with_suffix("")  # removes .gz
    pl.scan_parquet(str(parquet_path)).sink_csv(str(tmp_tsv), separator="\t")

    with open(tmp_tsv, "rb") as f_in, gzip.open(tsv_gz_path, "wb") as f_out:
        shutil.copyfileobj(f_in, f_out)

    tmp_tsv.unlink()
    return tsv_gz_path

def _summary_df_to_json(summary_df: pl.DataFrame) -> dict:
    return {
        "n_chunks": summary_df.height,
        "n_rows_total": int(summary_df["n_rows_written"].sum()) if summary_df.height > 0 else 0,
        "chunks": summary_df.to_dicts(),
    }

# -------------- Main query function --------------
def query_loops_bedpe_chr_to_chunks(
    loops_df: pl.DataFrame,
    chrom: str,
    out_dir: str | Path,
    resolution: Literal["10kbp"] = "10kbp",
    max_keys_per_chunk: int = 4000,
    chromapi_ids: list[int] | None = None,
) -> pl.DataFrame:
    validate_resolution(resolution)

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    loops_df = normalize_loop_table(loops_df=loops_df, chrom=chrom)
    if loops_df.is_empty():
        return EMPTY_CHUNK_SUMMARY.clone()

    resolved = _prepare_loop_keys(
        loops_df=loops_df,
        chrom=chrom,
        resolution=resolution,
    )
    if resolved.is_empty():
        return EMPTY_CHUNK_SUMMARY.clone()

    paths = chrom_group_paths(chrom=chrom, resolution=resolution)
    if not paths:
        return EMPTY_CHUNK_SUMMARY.clone()

    bin1_coords, bin2_coords = _get_bin_coords_for_keys(
        resolved_keys=resolved,
        resolution=resolution,
    )

    summaries: list[dict] = []
    chunk_id = 0

    for band_id_value in resolved["band_id"].unique().sort().to_list():
        subloops = resolved.filter(pl.col("band_id") == band_id_value)
        if subloops.is_empty():
            continue

        for start_idx in range(0, subloops.height, max_keys_per_chunk):
            loop_keys = subloops.slice(start_idx, max_keys_per_chunk)
            if loop_keys.is_empty():
                continue

            scan = (
                pl.scan_parquet(paths, storage_options=POLARS_S3_OPTIONS if USE_S3 else None)
                .select(
                    [
                        pl.col("BinID1").cast(pl.Int32),
                        pl.col("BinID2").cast(pl.Int32),
                        pl.col("dist").cast(pl.Int32),
                        pl.col("RawCount"),
                        pl.col("BalancedCount"),
                        pl.col("KR_OE"),
                        pl.col("ChromAPI_ID").cast(pl.Int32),
                    ]
                )
                # Derived rather than read: release 2's shards carry neither column, and
                # the loop keys above were built with the same divisors (dist // 10 and
                # dist // 100), so the join below still matches. Unlike the band clauses
                # in promoters/pixel_interactions, this predicate is not redundant — it
                # is what makes one band's chunk a fraction of the shard.
                .with_columns(band_expressions())
                .filter(pl.col("band_id") == int(band_id_value))
            )
            # Restrict to the selected sample group (metadata-chosen). None = all samples.
            if chromapi_ids is not None:
                scan = scan.filter(pl.col("ChromAPI_ID").is_in(chromapi_ids))
            part = (
                scan.join(
                    loop_keys.lazy(),
                    on=["BinID1", "BinID2", "dist", "band_id", "band_bucket"],
                    how="inner",
                )
                .collect()
            )

            if part.is_empty():
                del part
                gc.collect()
                continue

            part = (
                part.with_columns(
                    [
                        pl.col("ChromAPI_ID")
                        .replace_strict(_id_to_atlas(), return_dtype=pl.Utf8)
                        .alias("AtlasID"),
                    ]
                )
                .join(bin1_coords, on="BinID1", how="left")
                .join(bin2_coords, on="BinID2", how="left")
                .select(
                    [
                        # The caller's own loop identifier, carried through the join on
                        # loop_keys. Without it the output could not be matched back to
                        # the BEDPE, and a loop with no contacts in a sample simply had
                        # no row — indistinguishable from a loop that was never asked for.
                        "loopID",
                        # BinIDs kept, not dropped: this export was joining them to
                        # coordinates and then discarding the keys, so its output could
                        # not be joined back to a chromosome export or a BinID-keyed
                        # analysis — and re-deriving them is the unsafe operation
                        # (services/common.attach_bin_loci).
                        "BinID1",
                        "BinID2",
                        "chrom1",
                        "start1",
                        "end1",
                        "chrom2",
                        "start2",
                        "end2",
                        "AtlasID",
                        "RawCount",
                        "BalancedCount",
                        "KR_OE",
                    ]
                )
            )

            chunk_path = out_dir / f"{chrom}_band_id{int(band_id_value):04d}_chunk{chunk_id:05d}.parquet"
            part.write_parquet(chunk_path)

            summaries.append(
                {
                    "chrom": chrom,
                    "chunk_id": chunk_id,
                    "band_id": int(band_id_value),
                    "n_loops": loop_keys.height,
                    "n_rows_written": part.height,
                    "path": str(chunk_path),
                }
            )

            chunk_id += 1
            del part
            del loop_keys
            gc.collect()

        del subloops
        gc.collect()

    if not summaries:
        return EMPTY_CHUNK_SUMMARY.clone()

    return pl.DataFrame(summaries)

def finalize_loop_annotation_job(
    chunk_dir: str | Path,
    output_dir: str | Path,
    summary_df: pl.DataFrame | None = None,
    job_id: str | None = None,
    chrom: str | None = None,
    resolution: str | None = None,
) -> dict:
    chunk_dir = Path(chunk_dir)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    merged_parquet = output_dir / "annotated_loops.parquet"
    merged_tsv_gz = output_dir / "annotated_loops.tsv.gz"
    summary_json = output_dir / "summary.json"

    _merge_loop_chunks_to_parquet(chunk_dir, merged_parquet)
    _parquet_to_tsv_gz(merged_parquet, merged_tsv_gz)

    if summary_df is not None:
        summary_payload = _summary_df_to_json(summary_df)
        if job_id is not None:
            summary_payload["job_id"] = job_id
        if chrom is not None:
            summary_payload["chrom"] = chrom
        if resolution is not None:
            summary_payload["resolution"] = resolution

        with open(summary_json, "w") as f:
            json.dump(summary_payload, f, indent=2)

    return {
        "merged_parquet": str(merged_parquet),
        "merged_tsv_gz": str(merged_tsv_gz),
        "summary_json": str(summary_json) if summary_df is not None else None,
    }
