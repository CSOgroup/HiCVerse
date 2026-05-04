"""
Query system for genomic features.

This module provides API query helpers for genomic contacts across the Hi-C atlas.
It supports promoter-centric contact queries and region-based contact queries
against grouped Parquet files.
## TODO:
## this should be a feature on the wbesite.

"""
import json
from pathlib import Path
import polars as pl
from fastapi import HTTPException
from typing import Literal, Iterable

from config import (
    METADATA_FILE,
    MAX_REGION_SIZE,
    CIS_NEW,
    BIN_TABLES_PATHS,
)

GROUP_SIZE = 50
# --------------------------------------------------
# PATHS / CONFIG
# --------------------------------------------------
#PQ_BASE = Path(CIS_DATABASE)
#PQ_BASE = Path("/mnt/ndata/karol/atlas_api/data/pq_database")
## this only at 10bkp
RESOLUTION_TO_DIR = {
    "10kbp": "cis_10kbp",
    "100kbp": "cis_100kbp",
    "1Mbp": "cis_1Mbp",
}

BIN_TABLES: dict[str, pl.DataFrame] = {
    "10kbp": pl.read_csv(
        BIN_TABLES_PATHS["10kbp"],
        separator="\t",
        has_header=False,
        new_columns=["BinID", "chrom", "start", "end"],
     ).with_columns(pl.col("chrom").cast(pl.Categorical))
    }
    
SUPPORTED_RESOLUTIONS = {"10kbp"}
METADATA_FILE_PATH = '/mnt/ndata/karol/projects/atlas/metadata/master/MasterTable_full_metadata.csv'
M = pl.read_csv(METADATA_FILE_PATH, has_header=True).lazy()

# --------------------------------------------------
# LOOKUPS
# --------------------------------------------------
SAMPLE_TO_ID = json.load(open(PQ_BASE / "lookup_tables" / "AtlasID_to_chromAPI.json"))
ID_TO_SAMPLE = dict(zip(SAMPLE_TO_ID.values(), SAMPLE_TO_ID.keys()))

M_DF = pl.read_csv(METADATA_FILE_PATH, has_header=True)

ID_TO_ATLAS = dict(zip(
    M_DF["ChromAPI_ID"].cast(pl.Int64).to_list(),
    M_DF["AtlasID"].to_list(),
))

ID_TO_LINEAGE = dict(zip(
    M_DF["ChromAPI_ID"].cast(pl.Int64).to_list(),
    M_DF["AtlasCellLineage"].to_list(),
))

BIN_COORD_LOOKUP: dict[str, dict[int, tuple[str, int, int]]] = {}

for res, df in BIN_TABLES.items():
    BIN_COORD_LOOKUP[res] = {
        int(bin_id): (str(chrom), int(start), int(end))
        for bin_id, chrom, start, end in df.select(
            ["BinID", "chrom", "start", "end"]
        ).iter_rows()
    }

# --------------------------------------------------
# HELPERS
# --------------------------------------------------
def parse_samples(samples: str | Iterable[str]) -> list[str]:
    if isinstance(samples, str):
        return [s.strip() for s in samples.split(",") if s.strip()]
    return [str(s).strip() for s in samples if str(s).strip()]


def validate_resolution(resolution: str) -> None:
    if resolution not in SUPPORTED_RESOLUTIONS:
        raise HTTPException(400, f"Unsupported resolution: {resolution}")


def resolution_dir(resolution: str) -> Path:
    validate_resolution(resolution)
    return PQ_BASE / f"cis_{resolution}"


def group_num_from_id(chromapi_id: int) -> int:
    # IDs appear to be 0-based in your current code
    return chromapi_id // GROUP_SIZE + 1


def group_path(chrom: str, chromapi_id: int, resolution: str = "10kbp") -> Path:
    group_num = group_num_from_id(chromapi_id)
    return resolution_dir(resolution) / chrom / f"{chrom}_group{group_num:02d}.parquet"

def get_region_max_dist_and_band(bin_min: int, bin_max: int) -> tuple[int, int]:
    max_dist = bin_max - bin_min
    if max_dist < 0:
        raise HTTPException(400, "Invalid bin bounds")
    max_band_id = max_dist // 10
    return max_dist, max_band_id

def group_paths_for_samples(
    chrom: str,
    chromapi_ids: list[int],
    resolution: str = "10kbp",
) -> list[str]:
    paths = []
    for cid in chromapi_ids:
        pq = group_path(chrom=chrom, chromapi_id=cid, resolution=resolution)
        if pq.exists():
            paths.append(str(pq))
    return sorted(set(paths))


def get_band_ids_for_distance(max_bin_distance: int) -> list[int]:
    if max_bin_distance < 0:
        raise HTTPException(400, "max_bin_distance must be >= 0")
    return list(range(max_bin_distance // 10 + 1))


def get_region_bin_bounds(
    chrom: str,
    start: int,
    end: int,
    resolution: str,
) -> tuple[int, int] | None:
    bins = (
        BIN_TABLES[resolution]
        .filter(
            (pl.col("chrom") == chrom)
            & (pl.col("start") < end)
            & (pl.col("end") > start)
        )
        .select("BinID")
    )

    if bins.height == 0:
        return None

    bin_ids = bins.get_column("BinID").to_list()
    return min(bin_ids), max(bin_ids)

def get_single_bin_for_interval(
    chrom: str,
    start: int,
    end: int,
    resolution: str,
) -> int:
    if start >= end:
        raise HTTPException(400, "Interval start must be less than end")

    hits = (
        BIN_TABLES[resolution]
        .filter(
            (pl.col("chrom") == chrom)
            & (pl.col("start") < end)
            & (pl.col("end") > start)
        )
        .select("BinID")
    )

    if hits.height == 0:
        raise HTTPException(
            404,
            f"No bin found for interval {chrom}:{start}-{end} at {resolution}",
        )

    if hits.height > 1:
        raise HTTPException(
            400,
            f"Interval {chrom}:{start}-{end} spans multiple bins at {resolution}; "
            "pixel query requires exactly one bin per interval"
        )

    return int(hits.item(0, 0))

########################################
# new version
########################################


# this cahce blows up memory
# @lru_cache(maxsize=200_000)
# def get_single_bin_for_interval_cached(
#     chrom: str,
#     start: int,
#     end: int,
#     resolution: str,
# ) -> int:
#     return get_single_bin_for_interval(chrom, start, end, resolution)

def get_single_bin_for_interval(
    chrom: str,
    start: int,
    end: int,
    resolution: str,
) -> int:
    if start >= end:
        raise HTTPException(400, "Interval start must be less than end")

    bin_size = int(resolution.replace("kbp", "000").replace("Mbp", "000000"))
    
    if (end - start) > bin_size:
        raise HTTPException(
            400,
            f"Interval {chrom}:{start}-{end} spans multiple bins at {resolution}"
        )

    try:
        first_bin, first_start, _ = next(
            (bin_id, start, end) for bin_id, chrom_, start, end in BIN_TABLES[resolution].select(
                ["BinID", "chrom", "start", "end"]
            ).iter_rows()
            if chrom_ == chrom and start <= start < end
        )
    except KeyError:
        raise HTTPException(404, f"Unknown chromosome {chrom}")

    bin_idx_start = (start - first_start) // bin_size
    bin_idx_end = (max(end - 1, start) - first_start) // bin_size

    if bin_idx_start != bin_idx_end:
        raise HTTPException(
            400,
            f"Interval {chrom}:{start}-{end} spans multiple bins at {resolution}"
        )

    return first_bin + bin_idx_start

def query_pixel_contacts(
    chrom1: str,
    start1: int,
    end1: int,    
    chrom2: str,
    start2: int,
    end2: int,
    samples: str | list[str],
    resolution: Literal["10kbp", "50kbp", "100kbp"] = "10kbp",
    format: Literal["long", "wide"] = "long",
) -> pl.DataFrame:
    sample_list = parse_samples(samples)
    if not sample_list:
        raise HTTPException(400, "No samples provided")

    validate_resolution(resolution)

    if chrom1 != chrom2:
        raise HTTPException(
            400,
            "Current pixel query only supports cis queries where chrom1 == chrom2"
        )

    missing = [s for s in sample_list if s not in SAMPLE_TO_ID]
    if missing:
        raise HTTPException(404, f"Unknown samples: {', '.join(missing[:10])}")

    chromapi_ids = [int(SAMPLE_TO_ID[s]) for s in sample_list]

    # normalize upper-triangular
    bin_a = get_single_bin_for_interval(
        chrom=chrom1,
        start=start1,
        end=end1,
        resolution=resolution,
    )
    bin_b = get_single_bin_for_interval(
        chrom=chrom2,
        start=start2,
        end=end2,
        resolution=resolution,
    )
    
    if bin_a <= bin_b:
        q_bin1, q_bin2 = bin_a, bin_b
    else:
        q_bin1, q_bin2 = bin_b, bin_a

    dist = q_bin2 - q_bin1
    band_id = dist // 10

    paths = group_paths_for_samples(
        chrom=chrom1,
        chromapi_ids=chromapi_ids,
        resolution=resolution,
    )
    if not paths:
        return pl.DataFrame()

    raw = (
        pl.scan_parquet(paths)
        .select([
            "BinID1",
            "BinID2",
            "dist",
            "band_id",
            "band_bucket",
            "RawCount",
            "BalancedCount",
            "ChromAPI_ID",
        ])
        .filter(
            pl.col("ChromAPI_ID").is_in(chromapi_ids)
            & (pl.col("band_id") == band_id)
            & (pl.col("dist") == dist)
            & (pl.col("BinID1") == q_bin1)
            & (pl.col("BinID2") == q_bin2)
        )
        .collect()
    )

    if raw.is_empty():
        return raw

    # lookup bin coordinates
    bin1_chrom, bin1_start, bin1_end = BIN_COORD_LOOKUP[resolution][q_bin1]
    bin2_chrom, bin2_start, bin2_end = BIN_COORD_LOOKUP[resolution][q_bin2]
    out = raw.with_columns([
        pl.col("ChromAPI_ID").replace_strict(
        ID_TO_ATLAS,
        return_dtype=pl.Utf8,
    ).alias("AtlasID"),
    pl.col("ChromAPI_ID").replace_strict(
        ID_TO_LINEAGE,
        return_dtype=pl.Utf8,
    ).alias("AtlasCellLineage"),
    pl.lit(bin1_chrom).alias("chrom1"),
    pl.lit(bin1_start).alias("start1"),
    pl.lit(bin1_end).alias("end1"),
    pl.lit(bin2_chrom).alias("chrom2"),
    pl.lit(bin2_start).alias("start2"),
    pl.lit(bin2_end).alias("end2"),
    ]).select([
    "ChromAPI_ID",
    "AtlasID",
    "AtlasCellLineage",
    "BinID1",
    "BinID2",
    "dist",
    "band_id",
    "band_bucket",
    "chrom1",
    "start1",
    "end1",
    "chrom2",
    "start2",
    "end2",
    "RawCount",
    "BalancedCount",
])

    if format == "wide":
        out = out.pivot(
            values="RawCount",
            index=[
                "BinID1", "BinID2",
                "dist", "band_id", "band_bucket",
                "chrom1", "start1", "end1",
                "chrom2", "start2", "end2",
            ],
            on="AtlasID",
        )

    return out


## show all columns when in poalrs
pl.Config.set_tbl_cols(-1)
print(df)


###
from pathlib import Path
import gc
import polars as pl
from fastapi import HTTPException
from typing import Literal

BIN_SIZE_BP = {
    "10kbp": 10_000,
    "50kbp": 50_000,
    "100kbp": 100_000,
}

EMPTY_CHUNK_SUMMARY = pl.DataFrame({
    "chrom": [],
    "chunk_id": [],
    "group_value": [],
    "n_loops": [],
    "n_rows_written": [],
    "path": [],
})


def _get_chrom_bin_info(chrom: str, resolution: str) -> tuple[int, int, int]:
    """
    Return (first_bin_id, chrom_start_bp, bin_size_bp) for arithmetic bin mapping.
    Assumes bins for a chromosome are regular and contiguous.
    """
    bins = BIN_TABLES[resolution].filter(pl.col("chrom") == chrom).sort("start")
    if bins.is_empty():
        raise HTTPException(404, f"No bins found for {chrom} at {resolution}")

    first_bin = int(bins[0, "BinID"])
    chrom_start = int(bins[0, "start"])
    bin_size = BIN_SIZE_BP[resolution]
    return first_bin, chrom_start, bin_size


def _resolve_intervals_to_bins_arithmetic(
    loops_df: pl.DataFrame,
    chrom: str,
    resolution: str,
) -> pl.DataFrame:
    """
    Resolve BEDPE anchors to BinID1/BinID2 using arithmetic instead of bin-table joins.
    Requires intervals to fit within exactly one bin.
    """
    first_bin, chrom_start, bin_size = _get_chrom_bin_info(chrom, resolution)

    resolved = (
        loops_df
        .with_columns([
            (((pl.col("start1") - chrom_start) // bin_size) + first_bin).cast(pl.Int32).alias("BinID1"),
            ((((pl.col("end1") - 1) - chrom_start) // bin_size) + first_bin).cast(pl.Int32).alias("BinID1_end"),
            (((pl.col("start2") - chrom_start) // bin_size) + first_bin).cast(pl.Int32).alias("BinID2"),
            ((((pl.col("end2") - 1) - chrom_start) // bin_size) + first_bin).cast(pl.Int32).alias("BinID2_end"),
        ])
    )

    # each anchor must map to exactly one bin
    bad = resolved.filter(
        (pl.col("BinID1") != pl.col("BinID1_end")) |
        (pl.col("BinID2") != pl.col("BinID2_end"))
    )
    if not bad.is_empty():
        bad_loops = bad["loopID"].head(10).to_list()
        raise HTTPException(
            400,
            f"Some loops span multiple bins at {resolution}. Example loopIDs: {bad_loops}"
        )

    return (
        resolved
        .select([
            "loopID",
            pl.col("BinID1").cast(pl.Int32),
            pl.col("BinID2").cast(pl.Int32),
        ])
    )


def query_loops_bedpe_chr_to_chunks(
    loops_df: pl.DataFrame,
    chrom: str,
    out_dir: str | Path,
    resolution: Literal["10kbp", "50kbp", "100kbp"] = "10kbp",
    group_mode: Literal["band_bucket", "band_id"] = "band_bucket",
    max_keys_per_chunk: int = 5000,
) -> pl.DataFrame:
    """
    Query many cis loops from a BEDPE-like table for ONE chromosome and write results in chunks.

    Expected columns in loops_df:
        - loopID
        - chrom1
        - start1
        - end1
        - chrom2
        - start2
        - end2
    """
    validate_resolution(resolution)

    required_cols = {"loopID", "chrom1", "start1", "end1", "chrom2", "start2", "end2"}
    missing_cols = required_cols - set(loops_df.columns)
    if missing_cols:
        raise HTTPException(
            400,
            f"Missing required columns: {', '.join(sorted(missing_cols))}"
        )

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    loops_df = (
        loops_df
        .select([
            pl.col("loopID"),
            pl.col("chrom1").cast(pl.Utf8),
            pl.col("start1").cast(pl.Int64),
            pl.col("end1").cast(pl.Int64),
            pl.col("chrom2").cast(pl.Utf8),
            pl.col("start2").cast(pl.Int64),
            pl.col("end2").cast(pl.Int64),
        ])
        .filter(
            (pl.col("chrom1") == chrom) &
            (pl.col("chrom2") == chrom)
        )
    )

    if loops_df.is_empty():
        return EMPTY_CHUNK_SUMMARY.clone()

    # Arithmetic bin resolution instead of expensive bin joins
    resolved_bins = _resolve_intervals_to_bins_arithmetic(
        loops_df=loops_df,
        chrom=chrom,
        resolution=resolution,
    )

    if resolved_bins.is_empty():
        return EMPTY_CHUNK_SUMMARY.clone()

    # Normalize to upper triangle and compute distance hierarchy
    resolved = (
        resolved_bins
        .with_columns([
            pl.min_horizontal("BinID1", "BinID2").alias("BinID1n"),
            pl.max_horizontal("BinID1", "BinID2").alias("BinID2n"),
        ])
        .with_columns([
            (pl.col("BinID2n") - pl.col("BinID1n")).cast(pl.Int32).alias("dist"),
        ])
        .with_columns([
            (pl.col("dist") // 10).cast(pl.Int32).alias("band_id"),
            (pl.col("dist") // 100).cast(pl.Int32).alias("band_bucket"),
        ])
        .select([
            "loopID",
            pl.col("BinID1n").cast(pl.Int32).alias("BinID1"),
            pl.col("BinID2n").cast(pl.Int32).alias("BinID2"),
            "dist",
            "band_id",
            "band_bucket",
        ])
        .unique()
    )

    if resolved.is_empty():
        return EMPTY_CHUNK_SUMMARY.clone()

    paths = sorted(
        str(p)
        for p in resolution_dir(resolution).joinpath(chrom).glob(f"{chrom}_group*.parquet")
    )
    if not paths:
        return EMPTY_CHUNK_SUMMARY.clone()

    group_col = "band_bucket" if group_mode == "band_bucket" else "band_id"
    summaries: list[dict] = []
    chunk_id = 0

    # Precompute coords only for bins that actually appear in the requested loops
    bins = BIN_TABLES[resolution]
    needed_bins = sorted(set(resolved["BinID1"].to_list()) | set(resolved["BinID2"].to_list()))
    needed_bin_coords = (
        bins
        .filter(pl.col("BinID").is_in(needed_bins))
        .select([
            pl.col("BinID").cast(pl.Int32),
            pl.col("chrom").cast(pl.Utf8),
            pl.col("start").cast(pl.Int64),
            pl.col("end").cast(pl.Int64),
        ])
    )
    bin1_coords = needed_bin_coords.rename({
        "BinID": "BinID1",
        "chrom": "chrom1",
        "start": "start1",
        "end": "end1",
    })
    bin2_coords = needed_bin_coords.rename({
        "BinID": "BinID2",
        "chrom": "chrom2",
        "start": "start2",
        "end": "end2",
    })

    group_values = resolved[group_col].unique().sort().to_list()

    for group_value in group_values:
        print(f"Processing {chrom} {group_col}={group_value} with {resolved.filter(pl.col(group_col) == group_value).height} loops")
        subloops = resolved.filter(pl.col(group_col) == group_value)
        if subloops.is_empty():
            continue

        n = subloops.height
        for start_idx in range(0, n, max_keys_per_chunk):
            loop_keys = subloops.slice(start_idx, max_keys_per_chunk)
            if loop_keys.is_empty():
                continue

            needed_band_ids = loop_keys["band_id"].unique().sort().to_list()

            scan = (
                pl.scan_parquet(paths)
                .select([
                    pl.col("BinID1").cast(pl.Int32),
                    pl.col("BinID2").cast(pl.Int32),
                    pl.col("dist").cast(pl.Int32),
                    pl.col("band_id").cast(pl.Int32),
                    pl.col("band_bucket").cast(pl.Int32),
                    pl.col("RawCount"),
                    pl.col("BalancedCount"),
                    pl.col("ChromAPI_ID").cast(pl.Int32),
                ])
                .filter(
                    (pl.col(group_col) == int(group_value)) &
                    pl.col("band_id").is_in(needed_band_ids)
                )
            )

            part = (
                scan
                .join(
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
                part
                .with_columns([
                    pl.col("ChromAPI_ID").replace_strict(
                        ID_TO_ATLAS,
                        return_dtype=pl.Utf8,
                    ).alias("AtlasID"),
                    pl.col("ChromAPI_ID").replace_strict(
                        ID_TO_LINEAGE,
                        return_dtype=pl.Utf8,
                    ).alias("AtlasCellLineage"),
                ])
                .join(bin1_coords, on="BinID1", how="left")
                .join(bin2_coords, on="BinID2", how="left")
                .select([
                    "loopID",
                    "chrom1", "start1", "end1",
                    "chrom2", "start2", "end2",
                    "AtlasID",
                    "AtlasCellLineage",
                    "dist",
                    "band_id",
                    "band_bucket",
                    "RawCount",
                    "BalancedCount",
                ])
            )
            
            chunk_path = out_dir / f"{chrom}_{group_col}{int(group_value):03d}_chunk{chunk_id:05d}.parquet"
            part.write_parquet(chunk_path)
            summaries.append({
                "chrom": chrom,
                "chunk_id": chunk_id,
                "group_value": int(group_value),
                "n_loops": loop_keys.height,
                "n_rows_written": part.height,
                "path": str(chunk_path),
            })

            chunk_id += 1

            del part
            del loop_keys
            gc.collect()

        del subloops
        gc.collect()

    if not summaries:
        return EMPTY_CHUNK_SUMMARY.clone()

    return pl.DataFrame(summaries)

loops = '/mnt/ndata/karol/atlas_hic_public/master_loops/loops_autoX_loopID.tsv'
loops_df = pl.read_csv(loops, separator='\t')
     
## get chr1
lp_chr = loops_df.filter(pl.col('chrom1') == 'chr1')

## time it
import time
start_time = time.time()
df = query_loops_bedpe_chr_to_chunks(
    loops_df=lp_chr,
    chrom='chr1',
    out_dir='/mnt/ndata/karol/atlas_hic_public/master_loops/chr1_loops',
    resolution="10kbp",
    group_mode="band_id",
    max_keys_per_chunk=4000,
)
end_time = time.time()
print(f"Query completed in {end_time - start_time:.2f} seconds")

## for chr1 to 19
for chrom in [f"chr{i}" for i in range(1, 20)]:
    print(f"Processing {chrom}")
    lp_chr = loops_df.filter(pl.col('chrom1') == chrom)
    df = query_loops_bedpe_chr_to_chunks(
        loops_df=lp_chr,
        chrom=chrom,
        out_dir=f'/mnt/ndata/karol/atlas_hic_public/master_loops/by_chrom_parquet/{chrom}_loops',
        resolution="10kbp",
        group_mode="band_id",
        max_keys_per_chunk=5000,
    )
