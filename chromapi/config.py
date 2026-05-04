"""
chromAPI constants and configuration.
Configuration file for the HiC-Atlas API.
# TODO:
- Hi-c maps moved to photon. We should update the paths.
- consolidate os and pathlib usage, prefer pathlib
- clean up after grup meeting 
"""
import os
from pathlib import Path

# hard for dev
#CIS_NEW = "/mnt/ndata/karol/hicVerse/data/parquet_database"

DATA_ROOT = os.environ.get("DATA_ROOT")
HIC_PUBLIC_ROOT = os.environ.get("HIC_PUBLIC_ROOT")
JOBS_DIR = os.environ.get("JOBS_DIR")

CIS_PQ = os.path.join(DATA_ROOT, "atlas_parquet", "cis")
CIS_DATABASE = os.path.join(DATA_ROOT, "pq_database") # OLD PATH, should be removed eventually 
CIS_NEW = os.path.join(DATA_ROOT, "parquet_database")

SUB_PQ = os.path.join(CIS_NEW, "subcomps")

MCOOL_ROOT = os.path.join(HIC_PUBLIC_ROOT, "master_mcoolMaps")

#HIC_ROOT = os.path.join(HIC_PUBLIC_ROOT, "master_hicMaps")
SUBCOMP_ROOT = os.path.join(HIC_PUBLIC_ROOT, "master_subcomps", "domains_unmod_id")

META_DIR = os.path.join(DATA_ROOT, "metadata")

MCOOL_FILE_ATT = os.path.join(META_DIR, "master_mcool_fileInfo_20260127.tsv")
METADATA_FILE = os.path.join(META_DIR, "MasterTable_full_metadata.csv")
ATLAS_ID_FILE = os.path.join(META_DIR, "atlas_id.tsv")

MAX_REGION_SIZE = 50_000_000
DEFAULT_RESOLUTION = 50000

BIN_TABLES_PATHS = {
    "10kbp": os.path.join(CIS_NEW, "bin_tables", "bins_10kbp.tsv"),
    "50kbp": os.path.join(CIS_NEW, "bin_tables", "bins_50kbp.tsv"),
    "100kbp": os.path.join(CIS_NEW, "bin_tables", "bins_100kbp.tsv"),
}
    
