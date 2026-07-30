"""
chromAPI constants and configuration.
Configuration file for the HiC-Atlas API.

"""
import os
from pathlib import Path

DATA_ROOT = Path(os.environ["DATA_ROOT"]) 
JOBS_DIR = Path(os.environ["JOBS_DIR"])

_use_s3_raw = os.environ.get("USE_S3", "false").lower()
USE_S3 = _use_s3_raw in ("true", "1", "yes")

S3HV_BUCKET = os.environ.get("S3HV_BUCKET")
S3HV_ENDPOINT = os.environ.get("S3HV_ENDPOINT")
AWS_HV_PROFILE_R = os.environ.get("AWS_HV_PROFILE_R", "hicverse-r")

if USE_S3:
    PQ_DB = f"s3://{S3HV_BUCKET}/hot/db_parquet"
    POLARS_S3_OPTIONS = {
        "endpoint_url": S3HV_ENDPOINT,
        "profile": AWS_HV_PROFILE_R,
    }
else:
    PQ_DB = DATA_ROOT / "parquet_database"
    POLARS_S3_OPTIONS = None

print(f"Using S3: {USE_S3}")
print(f"PQ_DB: {PQ_DB}")
# Calder subcompartment parquets: {SUB_PQ}/{resolution}/{chrom}.parquet
# Override with the SUB_PQ env var when the data lives outside DATA_ROOT's default
# layout (`or` rather than a get() default, so an empty value also falls back).
SUB_PQ = Path(os.environ.get("SUB_PQ") or (DATA_ROOT / "parquet_calder"))
print(f"SUB_PQ: {SUB_PQ}")
META_DIR = DATA_ROOT / "metadata"

# Metadata local storage
LOOKUP_DIR = META_DIR / "lookup_tables"
META_MASTER = META_DIR / "MasterTable_full_metadata.csv"
META_HIGLASS_UUIDS = META_DIR / "MasterTable_HiGlassUUIDs.tsv"
MCOOL_FILE_ATT = META_DIR / "master_mcool_fileInfo_20260127.tsv"

# Home-page "Updates from hicVerse" feed — a plain JSON array edited on the server
# (no frontend rebuild needed). Override the path with UPDATES_FILE if desired.
UPDATES_FILE = Path(os.environ.get("UPDATES_FILE") or (META_DIR / "updates.json"))

# --- Sample submission system ---------------------------------------------
# SQLite write store for community sample submissions (pending curation). Kept
# separate from the read-only atlas; approved rows are appended to the curation
# CSV below and picked up by the next release rebuild — the atlas is never mutated
# in place. Override the path with SUBMISSIONS_DB (e.g. to a persistent volume).
SUBMISSIONS_DB = Path(os.environ.get("SUBMISSIONS_DB") or (DATA_ROOT / "submissions.sqlite"))
# Curation table that approved submissions are appended to.
SUBMISSIONS_CURATION_CSV = META_DIR / "MasterTable_curation_r2_revPending.csv"

# "Complete with AI" metadata completion. All optional: with no ANTHROPIC_API_KEY
# the completion endpoint returns 503 and the rest of the submission flow still works.
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY") or ""
COMPLETION_MODEL = os.environ.get("COMPLETION_MODEL") or "claude-sonnet-5"
# Dry-run: exercise the completion pipeline (GEO fetch + vocab snapping + UI) with a
# deterministic keyword heuristic instead of the LLM, so the flow can be tested without
# an API key. Ignored when ANTHROPIC_API_KEY is set (the real model takes precedence).
COMPLETION_DRY_RUN = (os.environ.get("COMPLETION_DRY_RUN", "").lower() in ("1", "true", "yes"))
# NCBI E-utilities — a key/email raises the rate limit but is not required.
NCBI_API_KEY = os.environ.get("NCBI_API_KEY") or ""
NCBI_EMAIL = os.environ.get("NCBI_EMAIL") or ""
# Shared secret gating the curator-only review endpoints (list / approve / reject).
CURATOR_API_KEY = os.environ.get("CURATOR_API_KEY") or ""
# Daily cap on AI-completion calls (crude abuse/cost guard; in-memory per process).
COMPLETION_DAILY_LIMIT = int(os.environ.get("COMPLETION_DAILY_LIMIT") or "200")
MAX_PIXEL_QUERY_SIZE = 600
MAX_REGION_SIZE = 50_000_000

# Per-sample heatmap limits. Cost is samples x bins on both sides: the JSON payload
# (19.9 MB measured at 426 samples / 201 bins) and the client-side SVG render, which
# draws one rect per cell plus annotation bars. Cap both axes — a sample-only cap
# doesn't bound it, since max_bin_distance=500 yields 1001 bins.
MAX_HEATMAP_SAMPLES = 300
MAX_HEATMAP_CELLS = 60_000  # samples x (2 * max_bin_distance + 1)

# Per-resolution region size limits (200 bins each → manageable scan + SVG load)
MAX_REGION_SIZE_BY_RESOLUTION: dict[str, int] = {
    "10kbp":  2_000_000,   # 200 bins
    "50kbp":  10_000_000,  # 200 bins
    "100kbp": 20_000_000,  # 200 bins
}

DEFAULT_RESOLUTION = 50000

SUPPORTED_RESOLUTIONS = ["10kbp", "50kbp", "100kbp"]

BIN_TABLES_PATHS = {
    "10kbp": os.path.join(META_DIR, "bin_tables", "bins_10kbp.tsv"),
    "50kbp": os.path.join(META_DIR, "bin_tables", "bins_50kbp.tsv"),
    "100kbp": os.path.join(META_DIR, "bin_tables", "bins_100kbp.tsv")
}

CHR_EXPORT_LIMITS = {
    "100kbp": 794,
    "50kbp": 250,
    "10kbp": 50,
}

EXPORT_ROW_GROUP_SIZE = {
    "100kbp": 100_000,
    "50kbp": 100_000,
    "10kbp": 500_000,
}

PARQUET_GROUP_SIZE = {
    "100kbp": 200,
    "50kbp": 100,
    "10kbp": 50,
}

EXPORT_COMPRESSION = "zstd"

BASE_COLUMNS = [
    "ChromAPI_ID",
    "BinID1",
    "BinID2",
    "dist",
    "band_id",
    "band_bucket",
]

VALUE_COLUMNS = [
    "RawCount",
    "BalancedCount",
    "KR_OE",
]

