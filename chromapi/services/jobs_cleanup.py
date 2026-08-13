"""Retention sweep for JOBS_DIR.

Nothing used to delete finished exports. Celery's ``result_expires`` (worker.py) drops
the *result record* from Redis after its TTL, but the Parquet file it points at stayed on
disk forever, so JOBS_DIR grew monotonically — the most likely way the box fills up
without anyone attacking it.

Two controls, because they fail differently:

  * **Age** (``JOBS_TTL_HOURS``) is the hygiene control. It reclaims space from ordinary
    finished exports nobody came back for.
  * **Size** (``JOBS_MAX_GB``) is the abuse control. A TTL alone does not bound the
    volume — the export endpoints are cheap to call, so a caller can fill any disk well
    inside the TTL window. When the tree is still over budget after the age sweep, the
    oldest entries go until it is under.

Both layouts under JOBS_DIR are handled: chromosome exports are single files
(``hicverse_{res}_{chrom}_{export_id}.parquet``), pixel exports are directories
(``{job_id}/pixels.parquet`` plus the uploaded BEDPE).

Deliberately mtime-based rather than "ask Celery what is still running": the result
backend is best-effort and a job that has been running longer than the TTL is already
past ``task_time_limit`` (35 min). The size sweep additionally refuses to touch anything
modified inside ``ACTIVE_GRACE_SECONDS``, so a large in-flight export cannot be deleted
out from under its own worker.
"""
from __future__ import annotations

import logging
import shutil
import time
from pathlib import Path

logger = logging.getLogger(__name__)

# The size sweep never deletes an entry younger than this, even when over budget —
# it would otherwise be able to remove a large export that is still being written.
ACTIVE_GRACE_SECONDS = 3600


def _entry_size(path: Path) -> int:
    if path.is_file():
        try:
            return path.stat().st_size
        except OSError:
            return 0
    total = 0
    for p in path.rglob("*"):
        try:
            if p.is_file():
                total += p.stat().st_size
        except OSError:
            continue
    return total


def _remove(path: Path) -> None:
    if path.is_dir():
        shutil.rmtree(path, ignore_errors=True)
    else:
        try:
            path.unlink()
        except OSError:
            pass


def sweep_jobs(
    root: Path | str,
    ttl_hours: int,
    max_gb: float,
    *,
    now: float | None = None,
) -> dict:
    """Delete expired exports, then trim to budget. Returns a stats dict.

    ``now`` is injectable so tests can age entries without sleeping.
    """
    root = Path(root)
    now = time.time() if now is None else now

    stats = {
        "scanned": 0,
        "removed_expired": 0,
        "removed_for_size": 0,
        "bytes_freed": 0,
        "bytes_remaining": 0,
        "skipped_active": 0,
    }

    if not root.is_dir():
        return stats

    entries = []
    for child in root.iterdir():
        try:
            mtime = child.stat().st_mtime
        except OSError:
            continue
        entries.append([child, mtime, _entry_size(child)])
        stats["scanned"] += 1

    # --- age sweep ---
    ttl_seconds = ttl_hours * 3600
    survivors = []
    for entry in entries:
        child, mtime, size = entry
        if ttl_seconds > 0 and (now - mtime) > ttl_seconds:
            _remove(child)
            stats["removed_expired"] += 1
            stats["bytes_freed"] += size
        else:
            survivors.append(entry)

    # --- size backstop, oldest first ---
    budget = int(max_gb * 1_000_000_000)
    total = sum(size for _, _, size in survivors)
    if budget > 0 and total > budget:
        survivors.sort(key=lambda e: e[1])  # oldest mtime first
        for child, mtime, size in survivors:
            if total <= budget:
                break
            if (now - mtime) < ACTIVE_GRACE_SECONDS:
                stats["skipped_active"] += 1
                continue
            _remove(child)
            stats["removed_for_size"] += 1
            stats["bytes_freed"] += size
            total -= size

    stats["bytes_remaining"] = total

    if stats["removed_expired"] or stats["removed_for_size"]:
        logger.info(
            "jobs sweep: removed %d expired + %d for size, freed %.1f MB, %.1f MB remain",
            stats["removed_expired"],
            stats["removed_for_size"],
            stats["bytes_freed"] / 1e6,
            stats["bytes_remaining"] / 1e6,
        )
    return stats
