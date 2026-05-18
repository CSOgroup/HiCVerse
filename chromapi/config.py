"""
chromAPI constants and configuration.
Configuration file for the HiC-Atlas API.
# TODO:
- Hi-c maps moved to photon. We should update the paths.
- consolidate os and pathlib usage, prefer pathlib
- add s3 bucket 

"""
import os
from pathlib import Path

DATA_ROOT = os.environ.get("DATA_ROOT")
HIC_PUBLIC = os.environ.get("HIC_PUBLIC_ROOT")
JOBS_DIR = Path(os.environ["JOBS_DIR"])

PQ_DB = os.path.join(DATA_ROOT, "parquet_database")
SUB_PQ = os.path.join(PQ_DB, "subcomps")

MCOOL_ROOT = os.path.join(HIC_PUBLIC, "master_mcoolMaps")
#MCOOL_S3_BUCKET = os.environ.get("MCOOL_S3_BUCKET")

#HIC_ROOT = os.path.join(HIC_PUBLIC_ROOT, "master_hicMaps")
SUBCOMP_ROOT = os.path.join(HIC_PUBLIC, "master_subcomps", "domains_unmod_id")

BIGBED_SUBCOMP_ROOT = Path(Path(DATA_ROOT)) / "parquet_database" / "subcomps" / "bigBed"

META_DIR = os.path.join(DATA_ROOT, "metadata")
META_MASTER = Path(META_DIR) / "MasterTable_full_metadata.csv"
META_HIGLASS = Path(META_DIR) / "MasterTable_HiGlass_viewconfigs.tsv"

MCOOL_FILE_ATT = os.path.join(META_DIR, "master_mcool_fileInfo_20260127.tsv")
METADATA_FILE = os.path.join(META_DIR, "MasterTable_full_metadata.csv")
ATLAS_ID_FILE = os.path.join(META_DIR, "atlas_id.tsv")

MAX_REGION_SIZE = 50_000_000
DEFAULT_RESOLUTION = 50000

SUPPORTED_RESOLUTIONS = ["10kbp", "50kbp", "100kbp"]

BIN_TABLES_PATHS = {
    "10kbp": os.path.join(PQ_DB, "bin_tables", "bins_10kbp.tsv"),
    "50kbp": os.path.join(PQ_DB, "bin_tables", "bins_50kbp.tsv"),
    "100kbp": os.path.join(PQ_DB, "bin_tables", "bins_100kbp.tsv")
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
    "100kbp": 100,
    "50kbp": 200,
    "10kbp": 500,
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
