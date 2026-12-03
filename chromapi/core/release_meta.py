"""
Release metadata from object storage, with a local backup.

When META_URI is set (e.g. s3://<bucket>/releases/r2.0/metadata, or a local release folder), the served
sample table and the .mcool file manifest come from that release folder — the same files collaborators
and the versioned database hold — instead of hand-copied files in META_DIR:

    tables/hv_metadata_web.tsv                    sample metadata for the platform (no QC verdicts)
    file_attributes/hv_file_attributes_mcool.json .mcool manifest (served at /api/v1/files/attributes)
    file_attributes/hv_file_attributes_mcool.tsv  same, tabular (attached to /metadata rows)

At startup each file is fetched into META_CACHE_DIR; if the store is unreachable the last good copy there is
used (and reported by /api/v1/metadata/source), so a storage outage does not stop the API. META_URI unset =
the previous behaviour (META_DIR/MasterTable_full_metadata.csv), which tests and local dev keep using.

The ID lookup tables and bin tables still come from META_DIR: they must stay in step with the contact
database the deployment reads (KR shards now, the Delta table later), so they move with that switch.
"""
from __future__ import annotations

import logging
import shutil
from pathlib import Path

logger = logging.getLogger(__name__)

FILES = (
    "tables/hv_metadata_web.tsv",
    "file_attributes/hv_file_attributes_mcool.json",
    "file_attributes/hv_file_attributes_mcool.tsv",
)

# What the last fetch did, for /api/v1/metadata/source.
STATUS: dict = {"uri": None, "source": None, "files": {}, "release": None}


def _s3_client():
    import boto3
    from config import S3HV_ENDPOINT, AWS_HV_PROFILE_R
    session = boto3.Session(profile_name=AWS_HV_PROFILE_R) if AWS_HV_PROFILE_R else boto3.Session()
    return session.client("s3", endpoint_url=S3HV_ENDPOINT)


def _release_label(uri: str) -> str | None:
    parts = [p for p in uri.rstrip("/").split("/") if p]
    return parts[-2] if len(parts) >= 2 and parts[-1] == "metadata" else None


def fetch(uri: str, cache_dir: Path) -> dict[str, Path]:
    """Bring FILES into cache_dir; returns {relpath: local path}. Raises only when a file is neither
    fetchable nor present in the cache."""
    cache_dir = Path(cache_dir)
    out, sources = {}, {}
    client = None
    for rel in FILES:
        dst = cache_dir / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_suffix(dst.suffix + ".part")
        try:
            if uri.startswith("s3://"):
                bucket, _, prefix = uri[5:].partition("/")
                client = client or _s3_client()
                client.download_file(bucket, f"{prefix.rstrip('/')}/{rel}", str(tmp))
            else:
                shutil.copyfile(Path(uri) / rel, tmp)
            tmp.replace(dst)
            sources[rel] = "store"
        except Exception as e:  # noqa: BLE001 — fall back to the last good copy
            tmp.unlink(missing_ok=True)
            if not dst.exists():
                raise RuntimeError(f"release metadata {rel}: not fetchable from {uri} ({type(e).__name__}: {e}) "
                                   f"and no backup in {cache_dir}") from e
            logger.warning("release metadata %s: fetch from %s failed (%s); using backup %s", rel, uri, e, dst)
            sources[rel] = "backup"
        out[rel] = dst
    STATUS.update(uri=uri, files=sources, release=_release_label(uri),
                  source="store" if all(v == "store" for v in sources.values()) else "backup")
    return out
