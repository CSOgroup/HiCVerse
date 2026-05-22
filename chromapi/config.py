"""
chromAPI constants and configuration.
Configuration file for the HiC-Atlas API.
# TODO:
- consolidate os and pathlib usage, prefer pathlib
"""
import os
from pathlib import Path

DATA_ROOT = Path(os.environ["DATA_ROOT"]) 
JOBS_DIR = Path(os.environ["JOBS_DIR"])

USE_S3 = os.environ['USE_S3'].lower() if 'USE_S3' in os.environ else 'false'

if USE_S3 in ['true', '1', 'yes']:
    USE_S3 = True
else:
    USE_S3 = False

S3HV_BUCKET = os.environ.get("S3HV_BUCKET")
S3HV_ENDPOINT = os.environ.get("S3HV_ENDPOINT")
AWS_HV_PROFILE_R = os.environ.get("AWS_HV_PROFILE_R", "hicverse-r")

if USE_S3:
    PQ_DB = f"s3://{S3HV_BUCKET}/hot/db_parquet"
    POLARS_S3_OPTIONS = {
        "aws_endpoint_url": S3HV_ENDPOINT,
        "aws_profile": AWS_HV_PROFILE_R,
    }
else:
    PQ_DB = DATA_ROOT / "parquet_database"
    POLARS_S3_OPTIONS = None

print(f"Using S3: {USE_S3}")
print(f"PQ_DB: {PQ_DB}")

USE_S3 = os.environ.get("USE_S3") 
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
SUB_PQ = DATA_ROOT / "parquet_calder"
META_DIR = DATA_ROOT / "metadata"

# Metadata local storage
LOOKUP_DIR = META_DIR / "lookup_tables"
META_MASTER = META_DIR / "MasterTable_full_metadata.csv"
META_HIGLASS = META_DIR / "MasterTable_HiGlass_viewconfigs.tsv"
BIGBED_SUBCOMP_ROOT = META_DIR / "subcomp_bigBed"
MCOOL_FILE_ATT = META_DIR / "master_mcool_fileInfo_20260127.tsv"
ATLAS_ID_FILE = META_DIR / "atlas_id.tsv"

# # metadata local storage
# META_MASTER = Path(META_DIR) / "MasterTable_full_metadata.csv"
# META_HIGLASS = Path(META_DIR) / "MasterTable_HiGlass_viewconfigs.tsv"
# BIGBED_SUBCOMP_ROOT = Path(Path(META_DIR)) / "subcomp_bigBed"
# MCOOL_FILE_ATT = Path(META_DIR) / "master_mcool_fileInfo_20260127.tsv"
#ATLAS_ID_FILE = os.path.join(META_DIR, "atlas_id.tsv")

MAX_PIXEL_QUERY_SIZE = 200
MAX_REGION_SIZE = 50_000_000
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

#MCOOL_ROOT = os.path.join(HIC_PUBLIC, "master_mcoolMaps")
#MCOOL_S3_BUCKET = os.environ.get("MCOOL_S3_BUCKET")
#HIC_ROOT = os.path.join(HIC_PUBLIC_ROOT, "master_hicMaps")
