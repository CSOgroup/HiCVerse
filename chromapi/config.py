"""
chromAPI constants and configuration.
Configuration file for the HiC-Atlas API.

"""
import os
from pathlib import Path

DATA_ROOT = Path(os.environ["DATA_ROOT"])
JOBS_DIR = Path(os.environ["JOBS_DIR"])

# Where the structured access log is written, in addition to stdout.
#
# Container stdout is NOT a record. Docker's json-file driver keeps it in the
# container's own directory, so `docker compose up --build` discards every line the
# previous container wrote — and this stack is rebuilt often. DATA_ROOT is a bind mount,
# so a file here outlives the container.
#
# This is the only durable answer to "who called what, when": Prometheus counters give
# rates per endpoint but cannot name a caller, and a per-request record cannot be
# reconstructed after the fact. Rotated daily; ACCESS_LOG_KEEP_DAYS of history.
ACCESS_LOG_DIR = Path(os.environ.get("ACCESS_LOG_DIR") or (DATA_ROOT / "logs"))
ACCESS_LOG_KEEP_DAYS = int(os.environ.get("ACCESS_LOG_KEEP_DAYS") or "400")

# Scan watch (core/scan_watch.py): flag a client that covers much of a chromosome, or of the
# genome, through the data endpoints within one session (no pause longer than WINDOW_S).
# Nothing is blocked; Grafana alerts on the hv_scan_coverage gauge.
SCAN_WATCH_ENABLED = (os.environ.get("SCAN_WATCH_ENABLED") or "1") not in ("0", "false", "no")
SCAN_WATCH_WINDOW_S = int(os.environ.get("SCAN_WATCH_WINDOW_S") or "3600")
SCAN_WATCH_CHROM_FRACTION = float(os.environ.get("SCAN_WATCH_CHROM_FRACTION") or "0.5")
SCAN_WATCH_GENOME_MB = int(os.environ.get("SCAN_WATCH_GENOME_MB") or "1000")
SCAN_WATCH_KEEP_S = int(os.environ.get("SCAN_WATCH_KEEP_S") or "21600")   # a flag stays visible 6 h

# Reference annotations (genes, cytobands) shipped *with the code* rather than in
# DATA_ROOT: they are identical on every host and change only when the asset is
# rebuilt, so keeping them in the image means there is no extra plane to provision
# per host. Built by scripts/utils/fetch_reference_annotations.sh.
ASSETS_DIR = Path(__file__).resolve().parent / "assets"
REF_GENOME = "hg38"

_use_s3_raw = os.environ.get("USE_S3", "false").lower()
USE_S3 = _use_s3_raw in ("true", "1", "yes")

S3HV_BUCKET = os.environ.get("S3HV_BUCKET")
S3HV_ENDPOINT = os.environ.get("S3HV_ENDPOINT")
# `or`, not a get() default: compose passes an unset var as "", which get() returns.
AWS_HV_PROFILE_R = os.environ.get("AWS_HV_PROFILE_R") or "hicverse-r"

# --------------------------------------------------------------------------------------
# Contact database: one Delta Lake table (see services/contacts.py for its layout).
#
# A release swap still moves three things together — the table (pinned by CONTACTS_VERSION),
# the metadata master and lookup_tables/AtlasID_to_chromAPI.json — and state.py refuses to
# start when they disagree. What changed from the sharded database: ChromAPI_ID is no longer
# an address. Files are found through the Delta log, and each sample's lineage partition and
# block come from the sample-block lookup written with the table (CONTACTS_SAMPLES).
#
#   CONTACTS_DB        table root: s3://bucket/contacts/pq_db_ice (the bucket mirror of the
#                      versioned database), or a local path
#   CONTACTS_VERSION   pin a table version (a release); unset = latest committed version
#   CONTACTS_SAMPLES   ChromAPI_ID, AtlasID, lineage, grp for every sample in the table
# --------------------------------------------------------------------------------------
_contacts_version = os.environ.get("CONTACTS_VERSION")
CONTACTS_VERSION = int(_contacts_version) if _contacts_version else None

if USE_S3:
    CONTACTS_DB = os.environ.get("CONTACTS_DB") or f"s3://{S3HV_BUCKET}/contacts/pq_db_ice"
    # delta-rs reads S3 itself (not through Polars' options), with object_store keys.
    # object_store does not read ~/.aws profiles: given only AWS_PROFILE it falls back to the
    # instance-metadata endpoint and times out (measured on the UNIL S3 endpoint, 30 Nov). So the keys are
    # taken from the environment if set, otherwise resolved from the read-only profile once,
    # here, with boto3 (already a dependency). Never logged.
    def _contacts_s3_credentials() -> dict:
        if os.environ.get("AWS_ACCESS_KEY_ID") and os.environ.get("AWS_SECRET_ACCESS_KEY"):
            keys = {"AWS_ACCESS_KEY_ID": os.environ["AWS_ACCESS_KEY_ID"],
                    "AWS_SECRET_ACCESS_KEY": os.environ["AWS_SECRET_ACCESS_KEY"]}
            if os.environ.get("AWS_SESSION_TOKEN"):
                keys["AWS_SESSION_TOKEN"] = os.environ["AWS_SESSION_TOKEN"]
            return keys
        try:
            import boto3
            creds = boto3.Session(profile_name=AWS_HV_PROFILE_R).get_credentials()
        except Exception:
            creds = None
        if creds is None:
            return {}
        c = creds.get_frozen_credentials()
        keys = {"AWS_ACCESS_KEY_ID": c.access_key, "AWS_SECRET_ACCESS_KEY": c.secret_key}
        if c.token:
            keys["AWS_SESSION_TOKEN"] = c.token
        return keys

    CONTACTS_STORAGE_OPTIONS = {
        "AWS_ENDPOINT_URL": S3HV_ENDPOINT or "",
        "AWS_ALLOW_HTTP": "true" if (S3HV_ENDPOINT or "").startswith("http://") else "false",
        "AWS_REGION": os.environ.get("AWS_REGION") or "us-east-1",
        "AWS_S3_ADDRESSING_STYLE": "path",
        **_contacts_s3_credentials(),
    }
    # Calder subcompartments (services/subcomp.py) are still plain Parquet read by Polars.
    POLARS_S3_OPTIONS = {
        "endpoint_url": S3HV_ENDPOINT,
        "profile": AWS_HV_PROFILE_R,
    }
else:
    CONTACTS_DB = Path(os.environ.get("CONTACTS_DB") or (DATA_ROOT / "pq_db_ice"))
    CONTACTS_STORAGE_OPTIONS = None
    POLARS_S3_OPTIONS = None

# The lookup sits next to the table as <table>_sample_blocks.parquet (same store, same release).
CONTACTS_SAMPLES = os.environ.get("CONTACTS_SAMPLES") or f"{str(CONTACTS_DB).rstrip('/')}_sample_blocks.parquet"

print(f"Using S3: {USE_S3}")
print(f"CONTACTS_DB: {CONTACTS_DB} (version {CONTACTS_VERSION or 'latest'})")
# Calder subcompartment parquets: {SUB_PQ}/{resolution}/{chrom}.parquet
#
# Follows CONTACTS_DB onto object storage, and for the same reason: the database is a few
# hundred MB per release and does not want to be a mount that has to exist, be correct
# and be writable on every host that runs the API.
#
# NOT wrapped in Path() any more. It used to be, which silently made an s3:// value into
# a relative path — "s3:/bucket/..." — that resolved against the working directory and
# then failed as a missing file, saying nothing about the scheme being the problem.
# services/subcomp.py joins it with join_uri(), which handles both forms.
#
# The env var still wins, so a local tree keeps working unchanged (`or` rather than a
# get() default, so an empty value also falls back).
_sub_pq_env = os.environ.get("SUB_PQ")
if _sub_pq_env:
    SUB_PQ = _sub_pq_env if _sub_pq_env.startswith("s3://") else Path(_sub_pq_env)
elif USE_S3:
    # The bucket mirrors the versioned database (2026-12-02): the CALDER parquet db is a
    # release-level product. Was hot/db_calder_v2 (removed after production moved here).
    SUB_PQ = f"s3://{S3HV_BUCKET}/releases/r2.0/compartments/calder/parquet_db"
else:
    SUB_PQ = DATA_ROOT / "parquet_calder"
print(f"SUB_PQ: {SUB_PQ}")
# Cooltools cis expected per sample (the denominator of every served O/E) and its autosome-pooled
# form, the P(s) behind /contacts/decay: {EXPECTED_DB}/expected_<res>.parquet and
# {EXPECTED_DB}/decay_autosomes_<res>.parquet. A release-level product (versioned database
# releases/<version>/contacts/expected/, built by hvtools expected-release); follows SUB_PQ onto S3.
_expected_env = os.environ.get("EXPECTED_DB")
if _expected_env:
    EXPECTED_DB = _expected_env if _expected_env.startswith("s3://") else Path(_expected_env)
elif USE_S3:
    EXPECTED_DB = f"s3://{S3HV_BUCKET}/releases/r2.0/contacts/expected"
else:
    EXPECTED_DB = DATA_ROOT / "contacts_expected"
print(f"EXPECTED_DB: {EXPECTED_DB}")
# Live metadata served in production. Holds real files for shared assets (bin tables,
# promoter lookups, colors) and for anything written at runtime, plus *relative* symlinks
# into the active release's frozen metadata — so a release cutover is a symlink swap
# rather than a migration. Relative matters: docker-compose mounts ./data:/data, so an
# absolute host path would resolve on the host and dangle inside the container.
# Set META_DIR to pin the pre-reorg layout (DATA_ROOT/metadata) without a rebuild.
META_DIR = Path(os.environ.get("META_DIR") or (DATA_ROOT / "hv_metadata"))
print(f"META_DIR: {META_DIR}")

# Metadata local storage
LOOKUP_DIR = META_DIR / "lookup_tables"
META_MASTER = META_DIR / "MasterTable_full_metadata.csv"
META_HIGLASS_UUIDS = META_DIR / "MasterTable_HiGlassUUIDs.tsv"
# mcool file-attribute table, keyed by AtlasID. state.load() joins the useful columns
# onto the master (see _attach_file_attributes), so this file is part of a release, not a
# standalone extra — it lives in META_DIR beside the master and the id map and moves with
# them. It used to be pinned into the release-1 tree, from when nothing read it.
#
# The two releases carry different schemas and the join tolerates that: release 1 has
# AtlasID / Path / AvailableResolutions / Normalizations, release 2 drops Path (files are
# addressed by AtlasID now) and adds Chromosomes / ChromSizes / NormQueryResolution.
# Whatever is absent simply comes through null.
MCOOL_FILE_ATT = Path(
    os.environ.get("MCOOL_FILE_ATT")
    or (META_DIR / "MasterTable_mcool_fileAttr.tsv")
)

# Release metadata from the object store (see core/release_meta.py): the served sample table and the
# .mcool manifest are read from META_URI (s3://<bucket>/releases/<release>/metadata or a local release
# folder) and kept in META_CACHE_DIR as the backup used when the store is unreachable. Unset = the previous
# META_MASTER / MCOOL_FILE_ATT files above. ID lookups and bin tables stay in META_DIR either way.
META_URI = os.environ.get("META_URI") or None
META_CACHE_DIR = Path(os.environ.get("META_CACHE_DIR") or (DATA_ROOT / "meta_cache"))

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

# Daily per-IP cap on stored community submissions. POST /submissions had no limit of
# any kind, while the AI endpoint beside it had three. Submitting a sample is a rare,
# deliberate act — this only needs to be generous enough for an honest submitter fixing
# mistakes, not for bulk entry.
SUBMISSION_PER_IP_DAILY = int(os.environ.get("SUBMISSION_PER_IP_DAILY") or "10")

# --- Response cache + rate limiter (Redis) --------------------------------
# A SEPARATE Redis instance from the Celery broker: the broker runs noeviction
# (never drop a queued task), whereas the cache must be evictable (allkeys-lru).
# Sharing one instance would let a full cache block broker writes. Both the
# response cache and the API-key rate-limit counters live here. Everything is
# fail-open: any cache/limiter error degrades to "no cache / allow", never a 500.
CACHE_REDIS_URL = os.environ.get("CACHE_REDIS_URL") or "redis://redis-cache:6379/0"
CACHE_ENABLED = (os.environ.get("CACHE_ENABLED", "true").lower() in ("1", "true", "yes"))
CACHE_TTL_DEFAULT = int(os.environ.get("CACHE_TTL_DEFAULT") or "900")  # 15 min
# Bumped on each data release to invalidate every cached response at once — it is
# baked into the cache-key namespace (hv:cache:v{DATA_VERSION}:...).
DATA_VERSION = os.environ.get("DATA_VERSION") or "1"

# --- Download embargo -------------------------------------------------------
# Until the HiCVerse papers are published, the harmonised files (.mcool maps, CALDER
# subcompartment BEDs, the download manifest, whole-chromosome CSV dumps) can be held back
# while the atlas stays explorable through the web app and the query API.
#   DOWNLOADS_EMBARGO=1  -> /files/{id}/mcool, /files/{id}/subcomp, /files/manifest and
#                           /compartments/chrom?format=csv answer 403 (core/embargo.py);
#                           the web app greys out its download controls and shows a notice.
#   EXPORTS_EMBARGO=1    -> the bulk export jobs (/exports/chromosome, /exports/pixels/*)
#                           answer 403 too. Off by default: exports are capped per job.
# Interactive queries (regions, promoters, compartments, metadata, contacts/decay) are
# never affected. SITE_CONTACT (optional) is returned with the 403 so callers know whom
# to ask; without it the body points at the About page.
def _flag(name: str) -> bool:
    return (os.environ.get(name) or "").strip().lower() in ("1", "true", "yes", "on")


DOWNLOADS_EMBARGO = _flag("DOWNLOADS_EMBARGO")
EXPORTS_EMBARGO = _flag("EXPORTS_EMBARGO")
SITE_CONTACT = os.environ.get("SITE_CONTACT") or ""

# --- API-key gating for exports -------------------------------------------
# Registry of keys that may submit export jobs, as "key1:owner1,key2:owner2".
# Empty => gating is OFF (endpoints stay open, logged once) so this can be rolled
# out before keys are provisioned; set the var to switch enforcement on.
EXPORT_API_KEYS = os.environ.get("EXPORT_API_KEYS") or ""
# Per-key daily export-submission quota (enforced via the Redis rate limiter).
EXPORT_DAILY_QUOTA = int(os.environ.get("EXPORT_DAILY_QUOTA") or "50")
# Per-key per-minute rate limit for gated heavy READ endpoints (external callers only).
API_READ_RATE_LIMIT = int(os.environ.get("API_READ_RATE_LIMIT") or "120")
# Extra origins (host[:port], comma-separated) treated as the trusted web UI in
# addition to same-Host requests — e.g. "localhost:4200" for `ng serve`. The gate
# exempts same-origin browser traffic so the frontend needs no key; empty = same-Host only.
TRUSTED_ORIGINS = os.environ.get("TRUSTED_ORIGINS") or ""

# Number of samples in the atlas, counted from the master table so caps that mean "all
# samples" follow the release (794 in release 1, 1,040 in release 2) instead of going stale.
# ATLAS_SIZE overrides; the fallback only applies if the table is missing at import time.
def _count_atlas_samples(path: Path, fallback: int = 1040) -> int:
    try:
        with open(path, encoding="utf-8") as fh:
            return max(sum(1 for line in fh if line.strip()) - 1, 1)   # minus the header
    except OSError:
        return fallback


ATLAS_SIZE = int(os.environ.get("ATLAS_SIZE") or _count_atlas_samples(META_MASTER))

# Per-resolution sample caps for metadata-selected pixel/loop exports. Pixel export is
# region-bounded, so coarser resolutions (fewer bins over a given span → far fewer contacts)
# are much cheaper and can be lenient; finer resolutions are heavier, so capped tighter.
# Each is env-overridable.
PIXEL_EXPORT_LIMITS = {
    "100kbp": int(os.environ.get("PIXEL_EXPORT_LIMIT_100KBP") or ATLAS_SIZE),   # lenient — all samples
    "50kbp":  int(os.environ.get("PIXEL_EXPORT_LIMIT_50KBP")  or "400"),
    "10kbp":  int(os.environ.get("PIXEL_EXPORT_LIMIT_10KBP")  or "200"),
}
# Fallback ceiling if a resolution isn't in the map (also the frontend's pre-load default).
MAX_PIXEL_EXPORT_SAMPLES = int(os.environ.get("MAX_PIXEL_EXPORT_SAMPLES") or str(max(PIXEL_EXPORT_LIMITS.values())))

# Samples per interactive query or comparison group (and per pixel request). Defaults to the
# whole atlas: a single query scales gently with group size (p95 2.8 s at 5 samples, 3.9 s at
# 426; scripts/loadtest/), and concurrency is bounded by the guards in core/limits.py instead.
MAX_PIXEL_QUERY_SIZE = int(os.environ.get("MAX_PIXEL_QUERY_SIZE") or ATLAS_SIZE)
MAX_REGION_SIZE = 50_000_000

# Upload ceiling for the BEDPE loop list (/exports/pixels/loops). No other layer bounds
# a request body — Traefik has no buffering middleware, nginx only serves the SPA, and
# uvicorn has no limit — so without this a multi-GB POST became a multi-GB resident
# allocation. A 1000-loop BEDPE (the max_loops cap in services/loop_input.py) is a few
# hundred kB, so this is ~50x headroom.
MAX_BEDPE_BYTES = int(os.environ.get("MAX_BEDPE_BYTES") or str(16 * 1024 * 1024))

# --- Your regions (POST /exports/regions, services/region_annotation.py) ---------------------------
# Annotate a user's BED against the domains of every selected map. Off unless REGIONS_ENABLED is set:
# the web app then shows the section as "coming soon". REGIONS_DOMAINS is the domains table built by
# scripts/utils/build_domains_table.py (local path or s3://). With DOWNLOADS_EMBARGO on, a group needs
# REGIONS_MIN_GROUP maps to be reported (only aggregates over maps are ever returned).
REGIONS_ENABLED = (os.environ.get("REGIONS_ENABLED") or "").strip().lower() in ("1", "true", "yes", "on")
_regions_env = os.environ.get("REGIONS_DOMAINS")
if _regions_env:
    REGIONS_DOMAINS = _regions_env if _regions_env.startswith("s3://") else Path(_regions_env)
elif USE_S3:
    REGIONS_DOMAINS = f"s3://{S3HV_BUCKET}/releases/r2.0/annotation/domains/domains.parquet"
else:
    REGIONS_DOMAINS = DATA_ROOT / "annotation" / "domains.parquet"
REGIONS_MAX = int(os.environ.get("REGIONS_MAX") or "50000")
REGIONS_MAX_WIDTH = int(os.environ.get("REGIONS_MAX_WIDTH") or "10000000")
REGIONS_MIN_GROUP = int(os.environ.get("REGIONS_MIN_GROUP") or "10")
MAX_BED_BYTES = int(os.environ.get("MAX_BED_BYTES") or str(16 * 1024 * 1024))

# Export retention. Nothing used to delete finished exports: Celery's result_expires
# drops the *result record* from Redis, not the Parquet file on disk, so JOBS_DIR grew
# without bound. The sweep is age-based, with a size backstop — a TTL alone does not
# stop someone filling the volume inside the TTL window.
JOBS_TTL_HOURS = int(os.environ.get("JOBS_TTL_HOURS") or "24")
JOBS_MAX_GB = float(os.environ.get("JOBS_MAX_GB") or "50")

# Per-sample heatmap limit. Cost is samples x bins on both sides: the JSON payload
# (19.9 MB measured at 426 samples / 201 bins) and the client-side SVG render, which
# draws one rect per cell plus annotation bars.
#
# The separate sample-count cap of 300 was removed: the cell budget already bounds the
# same cost and bounds it better. A flat sample cap is blind to bin count, so it was
# simultaneously too strict and too loose — at the heatmap's default max_bin_distance=50
# (101 bins) it refused groups the browser renders comfortably, and it would have allowed
# 300 samples x 1001 bins at max_bin_distance=500, which is five times this budget.
#
# What that means in practice: at the default 101 bins the ceiling is now ~594 samples
# rather than 300, and at wider bin distances it tightens automatically, which is the
# correct direction. The error already tells the caller which max_bin_distance would fit.
MAX_HEATMAP_CELLS = 60_000  # samples x (2 * max_bin_distance + 1)

# Batch download manifests (routers/files.py).
#
# Presigned URLs are bearer credentials — anyone holding one can fetch the object until it
# expires — so the TTL is a real trade rather than a free knob. The single-file download
# path signs for 3600s, which is right for one click but expires mid-transfer on a 50-file
# batch over a slow link, leaving a half-finished download and no obvious cause. 12 hours
# covers an overnight fetch without leaving day-long credentials in a text file.
MANIFEST_URL_TTL_SECONDS = int(os.environ.get("MANIFEST_URL_TTL_SECONDS") or 43_200)

# Not a cost limit: signing is a local operation with no network call, so 794 signatures
# would be cheap. It is there so a single unauthenticated request cannot hand out a
# credential for every object in the bucket at once.
MAX_MANIFEST_FILES = int(os.environ.get("MAX_MANIFEST_FILES") or 300)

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
    "100kbp": int(os.environ.get("CHR_EXPORT_LIMIT_100KBP") or ATLAS_SIZE),   # all samples
    "50kbp": 250,
    "10kbp": 50,
}

EXPORT_ROW_GROUP_SIZE = {
    "100kbp": 100_000,
    "50kbp": 100_000,
    "10kbp": 500_000,
}


# The chromosomes the query database holds — contact shards, Calder parquets and bin
# tables alike. chrY and chrM are in the mcools (state.py records hasChrY/hasChrM per
# sample) but were excluded from every derived store: chrY is empty for the female half
# of the collection, chrM is a 16 kb circle no bin table represents. state.load() asserts
# each bin table's chromosome set equals QUERY_CHROMOSOMES, so this cannot drift from the
# data it describes; services.common.validate_query_chrom() enforces it on every request.
#
# Before that check existed a request for chrY did not fail — it was answered. Region
# queries came back "No data found" (true, for the wrong reason) and every /compartments
# endpoint returned 200 with an empty data list: a blank chart, no explanation.
QUERY_CHROMOSOMES: tuple[str, ...] = tuple(f"chr{i}" for i in range(1, 23)) + ("chrX",)
EXCLUDED_CHROMOSOMES: tuple[str, ...] = ("chrY", "chrM")

EXPORT_COMPRESSION = "zstd"

# Columns read straight out of the contact table. band_id and band_bucket are NOT here:
# release 2 does not store them, and both are `dist // n` — services/common.py's
# band_expressions() derives them after the scan, so exports still emit them.
BASE_COLUMNS = [
    "ChromAPI_ID",
    "BinID1",
    "BinID2",
    "dist",
]

# Neutral names: the normalisation behind `balanced` / `oe` is a property of the table
# (ICE in release 2), recorded in its description, not of the column names.
VALUE_COLUMNS = [
    "raw_count",
    "balanced",
    "oe",
]

