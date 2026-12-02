"""Serve registered .mcool tilesets straight from S3 (private bucket), no FUSE mount.

Enabled only when HG_MCOOL_FROM_S3=yes; otherwise every function here returns the local
path unchanged and nothing else happens.

How it works
------------
clodius opens a cooler file once per process (``clodius.tiles.cooler.make_mats``) and keeps
``mats[path] = [h5py.File, tileset_info]``; every later tile or tileset_info call for that path
reuses the open handle. h5py accepts a Python file object, so for a tileset whose registered
datafile is ``<HG_MCOOL_S3_MATCH><AtlasID>.mcool`` (default ``mcool/``) we open
``s3://<S3HV_BUCKET>/<MCOOL_PREFIX><AtlasID>.mcool`` through fsspec (s3) with an on-disk block cache, let
clodius build its entry from that object, and file it under the registered path. The registry
(SQLite, uids, datafile names) is not touched.

The block cache keeps every 1 MiB block that was read on local disk, so a sample's first view
costs one S3 round trip per new block and later views read local disk. Measured on neutrino
(2026-12-02, clodius 0.20.4, UNIL S3, 2x2-tile batches): open ~1.1 s once per worker; first
tiles 0.1-0.5 s; repeats 0.08-0.13 s (local NAS-free disk: 0.08-0.10 s); tiles byte-identical
to the local file; ~30 MB cached per browsed sample.

Each gunicorn worker gets its own cache folder (``<HG_S3_CACHE_DIR>/w<pid>``): fsspec's block
cache keeps its index per process, and two processes writing one cache folder could clobber
each other's index. gunicorn_conf.child_exit removes a dead worker's folder.

Environment (shared with chromAPI, from the same env file)
-----------
HG_MCOOL_FROM_S3    yes|no -- HiGlass's own switch [no]. Deliberately not USE_S3: that one is
                    already on for chromAPI, and maps must not move before they are on S3.
S3HV_BUCKET         bucket                           (chromAPI's variable)
MCOOL_PREFIX        key prefix of the maps [samples/maps/mcool/] (chromAPI's download variable;
                    a missing trailing "/" is added)
S3HV_ENDPOINT       S3 endpoint URL                  (chromAPI's variable)
AWS_HV_PROFILE_R    read-only profile [hicverse-r], from the AWS_PROFILE_DIR mount at /root/.aws
HG_MCOOL_S3_MATCH   registered datafile prefix served from S3 [mcool/]
HG_S3_CACHE_DIR     block-cache root (local disk)    [/cache/mcool]
HG_S3_BLOCK_SIZE    bytes per cached block           [1048576]
HG_S3_CACHE_MAX_GB  per-worker cache cap, real disk use [20]; total <= WORKERS x this
HG_S3_CACHE_CHECK_S how often a worker checks its cache size, seconds [60]
"""
import logging
import os
import shutil
import threading
import time

import clodius.tiles.cooler as hgco

ENABLED = (os.environ.get("HG_MCOOL_FROM_S3") or "no").strip().lower() in ("yes", "true", "1", "on")
BUCKET = os.environ.get("S3HV_BUCKET") or ""
PREFIX = (os.environ.get("MCOOL_PREFIX") or "samples/maps/mcool/").strip("/") + "/"
ENDPOINT = os.environ.get("S3HV_ENDPOINT") or None
PROFILE = os.environ.get("AWS_HV_PROFILE_R") or "hicverse-r"
MATCH = os.environ.get("HG_MCOOL_S3_MATCH") or "mcool/"
CACHE_ROOT = os.environ.get("HG_S3_CACHE_DIR") or "/cache/mcool"
BLOCK_SIZE = int(os.environ.get("HG_S3_BLOCK_SIZE") or 1 << 20)
# Per-worker cap: once a worker's cache folder holds more than this (real disk use), the worker
# closes its S3 files and empties the folder; the next view reopens from S3 (~1 s, once).
# Disk use is therefore bounded by WORKERS x HG_S3_CACHE_MAX_GB.
MAX_BYTES = int(float(os.environ.get("HG_S3_CACHE_MAX_GB") or 20) * 1e9)
CHECK_EVERY_S = float(os.environ.get("HG_S3_CACHE_CHECK_S") or 60)

logger = logging.getLogger(__name__)

if ENABLED and not BUCKET:
    raise RuntimeError("HG_MCOOL_FROM_S3 is on but S3HV_BUCKET is empty")

_lock = threading.Lock()
_fs = None
_fs_pid = None
_opened = {}          # registered path -> fsspec file object, this process
_last_check = 0.0


def enabled():
    return ENABLED


def worker_cache_dir(pid=None):
    return os.path.join(CACHE_ROOT, f"w{pid or os.getpid()}")


def remove_worker_cache(pid):
    """Called from gunicorn's child_exit: a dead worker's cache is never read again."""
    if enabled():
        shutil.rmtree(worker_cache_dir(pid), ignore_errors=True)


def _filesystem():
    """One block-caching S3 filesystem per process (gunicorn forks after import)."""
    global _fs, _fs_pid
    pid = os.getpid()
    if _fs is None or _fs_pid != pid:
        import fsspec
        target = {"default_block_size": BLOCK_SIZE, "default_cache_type": "none", "profile": PROFILE}
        if ENDPOINT:
            target["client_kwargs"] = {"endpoint_url": ENDPOINT}
        _fs = fsspec.filesystem(
            "blockcache", target_protocol="s3", target_options=target,
            cache_storage=worker_cache_dir(pid), check_files=False, expiry_time=False,
            skip_instance_cache=True)   # a fresh instance after a flush, not fsspec's cached one
        _fs_pid = pid
    return _fs


def s3_key(datafile_name):
    """mcool/SCA00001.mcool -> <bucket>/<MCOOL_PREFIX>SCA00001.mcool"""
    return f"{BUCKET}/{PREFIX}{datafile_name[len(MATCH):]}"


def cache_bytes(folder=None):
    """Real disk use of a cache folder. Block-cache files are sparse (they have the size of the
    whole .mcool but only the fetched blocks are allocated), so count allocated blocks."""
    total = 0
    for root, _, files in os.walk(folder or worker_cache_dir()):
        for f in files:
            try:
                total += os.stat(os.path.join(root, f)).st_blocks * 512
            except FileNotFoundError:
                pass
    return total


def _flush():
    """Close every S3-backed file this worker opened and empty its cache folder."""
    global _fs
    for path, fobj in list(_opened.items()):
        entry = hgco.mats.pop(path, None)
        for handle in ((entry[0],) if entry else ()) + (fobj,):
            try:
                handle.close()
            except Exception:
                pass
    _opened.clear()
    _fs = None
    shutil.rmtree(worker_cache_dir(), ignore_errors=True)


def _maybe_trim():
    """At most every CHECK_EVERY_S seconds: flush if the cache is over MAX_BYTES."""
    global _last_check
    now = time.monotonic()
    if now - _last_check < CHECK_EVERY_S:
        return
    _last_check = now
    used = cache_bytes()
    if used > MAX_BYTES:
        logger.warning("s3_cooler: worker %s cache %.0f MB > %.0f MB cap, flushing %d open maps",
                       os.getpid(), used / 1e6, MAX_BYTES / 1e6, len(_opened))
        _flush()


def cooler_path(tileset):
    """The path to hand clodius for a cooler tileset.

    For an S3-served tileset this also makes sure clodius already holds an open handle under
    that path, so clodius never tries to open the (absent) local file itself.
    """
    path = tileset.datafile.path
    name = tileset.datafile.name
    if not ENABLED or not name.startswith(MATCH):
        return path
    with _lock:
        _maybe_trim()
        if path not in hgco.mats:
            fobj = _filesystem().open(s3_key(name), "rb")
            hgco.make_mats(fobj)                       # keyed by the file object ...
            hgco.mats[path] = hgco.mats.pop(fobj)      # ... re-filed under the registered path
            _opened[path] = fobj
    return path
