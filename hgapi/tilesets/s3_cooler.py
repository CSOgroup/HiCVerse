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
"""
import os
import shutil
import threading

import clodius.tiles.cooler as hgco

ENABLED = (os.environ.get("HG_MCOOL_FROM_S3") or "no").strip().lower() in ("yes", "true", "1", "on")
BUCKET = os.environ.get("S3HV_BUCKET") or ""
PREFIX = (os.environ.get("MCOOL_PREFIX") or "samples/maps/mcool/").strip("/") + "/"
ENDPOINT = os.environ.get("S3HV_ENDPOINT") or None
PROFILE = os.environ.get("AWS_HV_PROFILE_R") or "hicverse-r"
MATCH = os.environ.get("HG_MCOOL_S3_MATCH") or "mcool/"
CACHE_ROOT = os.environ.get("HG_S3_CACHE_DIR") or "/cache/mcool"
BLOCK_SIZE = int(os.environ.get("HG_S3_BLOCK_SIZE") or 1 << 20)

if ENABLED and not BUCKET:
    raise RuntimeError("HG_MCOOL_FROM_S3 is on but S3HV_BUCKET is empty")

_lock = threading.Lock()
_fs = None
_fs_pid = None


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
            cache_storage=worker_cache_dir(pid), check_files=False, expiry_time=False)
        _fs_pid = pid
    return _fs


def s3_key(datafile_name):
    """mcool/SCA00001.mcool -> <bucket>/<MCOOL_PREFIX>SCA00001.mcool"""
    return f"{BUCKET}/{PREFIX}{datafile_name[len(MATCH):]}"


def cooler_path(tileset):
    """The path to hand clodius for a cooler tileset.

    For an S3-served tileset this also makes sure clodius already holds an open handle under
    that path, so clodius never tries to open the (absent) local file itself.
    """
    path = tileset.datafile.path
    name = tileset.datafile.name
    if not ENABLED or not name.startswith(MATCH) or path in hgco.mats:
        return path
    with _lock:
        if path not in hgco.mats:
            fobj = _filesystem().open(s3_key(name), "rb")
            hgco.make_mats(fobj)                       # keyed by the file object ...
            hgco.mats[path] = hgco.mats.pop(fobj)      # ... re-filed under the registered path
    return path
