"""Tests for the JOBS_DIR retention sweep (services/jobs_cleanup.py).

Nothing deleted finished exports before this: Celery's result_expires drops the result
record from Redis, not the Parquet file, so JOBS_DIR grew without bound. These cover both
controls and, importantly, the safety rail — the size sweep must never delete an export
that is still being written.

`now` is injected throughout so entries can be aged without sleeping.
"""
import time

import pytest

from services.jobs_cleanup import ACTIVE_GRACE_SECONDS, sweep_jobs

HOUR = 3600
NOW = 1_760_000_000.0  # fixed clock; any value works


def _mk_file(root, name, size, age_hours, now=NOW):
    p = root / name
    p.write_bytes(b"\0" * size)
    ts = now - age_hours * HOUR
    import os
    os.utime(p, (ts, ts))
    return p


def _mk_job_dir(root, name, size, age_hours, now=NOW):
    d = root / name
    d.mkdir()
    (d / "pixels.parquet").write_bytes(b"\0" * size)
    ts = now - age_hours * HOUR
    import os
    os.utime(d / "pixels.parquet", (ts, ts))
    os.utime(d, (ts, ts))
    return d


def test_missing_root_is_not_an_error(tmp_path):
    stats = sweep_jobs(tmp_path / "does-not-exist", ttl_hours=24, max_gb=50)
    assert stats["scanned"] == 0
    assert stats["removed_expired"] == 0


def test_expired_entries_removed_fresh_kept(tmp_path):
    old = _mk_file(tmp_path, "hicverse_50kbp_chr1_aaaaaaaaaaaa.parquet", 100, age_hours=30)
    new = _mk_file(tmp_path, "hicverse_50kbp_chr2_bbbbbbbbbbbb.parquet", 100, age_hours=2)

    stats = sweep_jobs(tmp_path, ttl_hours=24, max_gb=50, now=NOW)

    assert not old.exists(), "entry older than the TTL must be removed"
    assert new.exists(), "entry inside the TTL must survive"
    assert stats["removed_expired"] == 1


def test_both_layouts_are_swept(tmp_path):
    """Chromosome exports are files; pixel exports are directories."""
    f = _mk_file(tmp_path, "hicverse_10kbp_chr3_cccccccccccc.parquet", 50, age_hours=48)
    d = _mk_job_dir(tmp_path, "11111111-2222-3333-4444-555555555555", 50, age_hours=48)

    sweep_jobs(tmp_path, ttl_hours=24, max_gb=50, now=NOW)

    assert not f.exists()
    assert not d.exists(), "job directories must be removed whole, not left empty"


def test_size_backstop_trims_oldest_first(tmp_path):
    """A TTL alone cannot bound the volume — everything here is inside the TTL."""
    oldest = _mk_file(tmp_path, "a.parquet", 600, age_hours=10)
    middle = _mk_file(tmp_path, "b.parquet", 600, age_hours=8)
    newest = _mk_file(tmp_path, "c.parquet", 600, age_hours=6)

    # Budget fits one 600-byte entry.
    stats = sweep_jobs(tmp_path, ttl_hours=24, max_gb=700 / 1e9, now=NOW)

    assert not oldest.exists()
    assert not middle.exists()
    assert newest.exists(), "the newest entry should be the last one standing"
    assert stats["removed_expired"] == 0, "these were all inside the TTL"
    assert stats["removed_for_size"] == 2
    assert stats["bytes_remaining"] <= 700


def test_size_sweep_never_deletes_an_in_flight_export(tmp_path):
    """The safety rail: a running export must not be deleted out from under its worker."""
    active = _mk_file(tmp_path, "running.parquet", 5000, age_hours=0)

    stats = sweep_jobs(tmp_path, ttl_hours=24, max_gb=1 / 1e9, now=NOW)

    assert active.exists(), "entries inside ACTIVE_GRACE_SECONDS must be skipped"
    assert stats["skipped_active"] == 1
    assert stats["removed_for_size"] == 0


def test_grace_window_expires(tmp_path):
    """Just past the grace window, the same entry is eligible again."""
    stale = _mk_file(tmp_path, "stale.parquet", 5000,
                     age_hours=(ACTIVE_GRACE_SECONDS / HOUR) + 1)

    stats = sweep_jobs(tmp_path, ttl_hours=24, max_gb=1 / 1e9, now=NOW)

    assert not stale.exists()
    assert stats["removed_for_size"] == 1


def test_under_budget_and_inside_ttl_is_a_no_op(tmp_path):
    keep = _mk_file(tmp_path, "keep.parquet", 100, age_hours=1)

    stats = sweep_jobs(tmp_path, ttl_hours=24, max_gb=50, now=NOW)

    assert keep.exists()
    assert stats["removed_expired"] == 0
    assert stats["removed_for_size"] == 0
    assert stats["scanned"] == 1


def test_ttl_matches_result_expires():
    """The on-disk TTL must not outlive the Celery result record that advertises it.

    The download URL is only discoverable through the status endpoint, so a file that
    outlives its result record is unreachable — that was the 1h/24h mismatch.
    """
    from config import JOBS_TTL_HOURS
    from worker import celery_app

    assert celery_app.conf.result_expires >= JOBS_TTL_HOURS * HOUR
