#!/usr/bin/env python3
"""Publish the release-2 .mcool files to object storage, keyed by AtlasID.

Release 1 stored them under their AtlasEntry, split across cold/mcool/{4DN,ENCODE,NCBI,
other}/, so the API had to LIST every prefix and prefix-match filenames to find one — and
renaming a sample's AtlasEntry silently broke its download. Release 2 keys them by
AtlasID: one flat prefix, `{prefix}{AtlasID}.mcool`, a key the API derives without asking
the bucket anything (routers/files.py:mcool_key).

Source is the NAS store HiGlass already serves from, so what a user downloads is byte-for
byte what the viewer renders. Copying the release-1 objects forward instead would be
cheaper but wrong: of the 761 samples the two releases share, only 324 are even the same
size — the other 437 were reprocessed.

Resumable: an object already present with a matching size is skipped, so an interrupted
run picks up where it stopped. Run --dry-run first; it prints exactly what would move.

Release 2 is already published — all 1040 are under samples/maps/mcool/ and match the NAS
byte for byte — so today this is a top-up tool for samples added later, and a dry run
is the cheapest way to confirm the store is still complete.

    python3 scripts/aws/upload_mcool_by_id.py --dry-run
    python3 scripts/aws/upload_mcool_by_id.py --jobs 8

Needs S3HV_BUCKET, S3HV_ENDPOINT and a writable profile (AWS_HV_PROFILE_RW).
"""
import argparse
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import boto3
import polars as pl
from boto3.s3.transfer import TransferConfig
from botocore.exceptions import ClientError

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SRC = ROOT / "nasdcsr/D1c/higlass_db/prod_db/data/media/mcool"
DEFAULT_MASTER = ROOT / "data/release2/metadata/master/MasterTable_full_metadata.csv"

_print_lock = threading.Lock()


def log(msg):
    with _print_lock:
        print(msg, flush=True)


def head_size(s3, bucket, key):
    """Object size, or None if it is not there."""
    try:
        return s3.head_object(Bucket=bucket, Key=key)["ContentLength"]
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
            return None
        raise


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", type=Path, default=DEFAULT_SRC)
    ap.add_argument("--master", type=Path, default=DEFAULT_MASTER)
    ap.add_argument("--prefix", default=os.environ.get("MCOOL_PREFIX", "samples/maps/mcool/"))
    ap.add_argument("--bucket", default=os.environ.get("S3HV_BUCKET", ""))
    ap.add_argument("--endpoint", default=os.environ.get("S3HV_ENDPOINT", ""))
    ap.add_argument("--profile", default=os.environ.get("AWS_HV_PROFILE_RW", "hicverse-rw"))
    # 8 samples at a time: single-stream CIFS reads measured ~19 MB/s and saturated at
    # ~117 MB/s across 8 streams, so more workers buy nothing and just hold more memory.
    ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    if not args.bucket or not args.endpoint:
        sys.exit("set S3HV_BUCKET and S3HV_ENDPOINT (or pass --bucket/--endpoint)")

    atlas_ids = pl.read_csv(args.master, infer_schema_length=5000)["AtlasID"].to_list()
    session = boto3.Session(profile_name=args.profile)
    s3 = session.client("s3", endpoint_url=args.endpoint)

    log(f"master   {args.master}  ({len(atlas_ids)} samples)")
    log(f"source   {args.src}")
    log(f"target   s3://{args.bucket}/{args.prefix}")
    log(f"profile  {args.profile}\n")

    # Plan first, always — the dry run and the real run agree by construction.
    todo, skip_same, missing_src = [], [], []
    total_bytes = 0
    for atlas_id in atlas_ids:
        local = args.src / f"{atlas_id}.mcool"
        if not local.exists():
            missing_src.append(atlas_id)
            continue
        size = local.stat().st_size
        remote = head_size(s3, args.bucket, f"{args.prefix}{atlas_id}.mcool")
        if remote == size:
            skip_same.append(atlas_id)
        else:
            todo.append((atlas_id, local, size))
            total_bytes += size

    log(f"already uploaded : {len(skip_same)}")
    log(f"to upload        : {len(todo)}  ({total_bytes / 1e12:.2f} TB)")
    if missing_src:
        log(f"NOT ON THE NAS   : {len(missing_src)}  {missing_src[:10]}")
    if args.dry_run or not todo:
        log("\n(dry run — nothing written)" if args.dry_run else "\nnothing to do")
        return

    cfg = TransferConfig(multipart_threshold=64 * 1024 * 1024,
                         multipart_chunksize=64 * 1024 * 1024,
                         max_concurrency=4)
    done = [0]
    sent = [0]
    started = time.time()

    def put(job):
        atlas_id, local, size = job
        s3.upload_file(str(local), args.bucket, f"{args.prefix}{atlas_id}.mcool", Config=cfg)
        with _print_lock:
            done[0] += 1
            sent[0] += size
            rate = sent[0] / max(time.time() - started, 1e-9) / 1e6
            print(f"  [{done[0]:>4}/{len(todo)}] {atlas_id}  "
                  f"{size / 1e9:6.2f} GB  {sent[0] / 1e12:5.2f} TB done  {rate:6.1f} MB/s",
                  flush=True)

    failed = []
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        futures = {pool.submit(put, j): j[0] for j in todo}
        for fut in as_completed(futures):
            try:
                fut.result()
            except Exception as exc:
                failed.append((futures[fut], f"{type(exc).__name__}: {exc}"))

    log(f"\nuploaded {done[0]} of {len(todo)} in {(time.time() - started) / 3600:.2f} h")
    if failed:
        log(f"FAILED {len(failed)}:")
        for atlas_id, err in failed[:20]:
            log(f"  {atlas_id}  {err}")
        sys.exit(1)


main()
