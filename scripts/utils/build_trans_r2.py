#!/usr/bin/env python3
"""Build the release-2 1 Mbp trans contact store.

Release 1 dumped trans contacts for 783 samples into data/release1/trans_contact/ as
uncompressed TSV (143 GB). Release 2 had none, and the 267 samples added in r2 had never had
trans extracted at all, though every one of them reports Included_Trans_Contacts = Yes.

Rather than re-extract all 1040 -- which would be correct but wasteful -- this reuses the r1
dump wherever the underlying map is unchanged, and re-extracts only where it is not. The
authority for "do not trust the r1 dump" is

    data/release2/metadata/master/blacklist/r1_blacklist_ids.txt

Independently derived confirmation: comparing total_cis_contacts between the r1 backup master
and the r2 master flags exactly 14 changed samples, and all 14 are on that blacklist. The
blacklist is the wider set (37), the rest flagged for reasons other than a changed map.

That check matters. SCA00346 is a *different physical sample* between releases -- 639.5M vs
336.0M cis contacts under a different accession -- so copying its r1 dump would silently
mislabel it. SCA00265 by contrast was only relabelled Cancer -> Disorder with identical
counts, and is safe. Matching on AtlasID alone cannot tell those two cases apart.

Three outcomes, partitioning all 1040 exactly:

    copy     746   in the r2 master, has an r1 dump, not blacklisted, trans = Yes
    extract  283   267 new r2 samples + 16 blacklisted ones still in the r2 master
    skip      11   Included_Trans_Contacts != Yes; no trans exists upstream

Both paths apply the SAME contig filter (chr1-22, X, Y) and the same validation, which is what
makes the two halves interchangeable. Release 1 applied no filter and is inconsistent with
itself as a result -- SCA00001 carries 2559 chrM rows, SCA00050 none -- and 73 of the mcools
still to be extracted carry chrM, so an unfiltered extraction would recreate that split inside
the new store. chrM is no loss here: trans contacts to a 16.6 kb circular genome are
overwhelmingly mapping artefact. chrY is kept.

Extraction uses hictk rather than cooler: its native --trans-only removes the awk cis filter,
it is faster (6.9 s vs 11.0 s per sample), and /usr/bin/cooler on this host is broken anyway
(python2 shebang, no python2). Validated against the real release-1 artefact -- re-dumping
SCA00001 reproduces data/release1/trans_contact/SCA00001_trans.tsv byte for byte once chrM is
excluded, 3,602,130 rows on both sides.

Usage:
    python3 scripts/utils/build_trans_r2.py --out data/release2/trans_contact --workers 8
    python3 scripts/utils/build_trans_r2.py --out ... --stage extract --overwrite
"""
from __future__ import annotations

import argparse
import hashlib
import os
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

DEF_R1_TRANS = REPO / "data/release1/trans_contact"
DEF_MCOOL    = REPO / "data/release2/maps/master_mcool"
DEF_MASTER   = REPO / "data/release2/metadata/master/MasterTable_full_metadata.csv"
DEF_R1_MASTER= REPO / "data/release2/metadata/backup_fromR1/MasterTable_full_metadata.csv"
DEF_BLACKLIST= REPO / "data/release2/metadata/master/blacklist/r1_blacklist_ids.txt"
DEF_HICTK    = Path(os.environ.get("HICTK") or shutil.which("hictk") or "hictk")

RESOLUTION = 1_000_000
CANONICAL = [f"chr{i}" for i in range(1, 23)] + ["chrX", "chrY"]

# One awk program for both paths. It filters and counts in the same pass the data has to be
# read in anyway, so validation is free. Stats go to stderr so stdout stays pure TSV.
AWK = (
    'BEGIN{FS=OFS="\\t"; split("' + " ".join(CANONICAL) + '", a, " "); for(i in a) OK[a[i]]=1}\n'
    '{ n++;\n'
    '  if (NF != 7)            { badcols++; next }\n'
    '  if ($1 == $4)           { cis++;     next }\n'
    '  if (!($1 in OK) || !($4 in OK)) { dropped++; next }\n'
    '  kept++; print }\n'
    'END{ printf "STATS\\t%d\\t%d\\t%d\\t%d\\t%d\\n", n, kept, cis, dropped, badcols > "/dev/stderr" }'
)


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--r1-trans", type=Path, default=DEF_R1_TRANS)
    p.add_argument("--mcool-dir", type=Path, default=DEF_MCOOL)
    p.add_argument("--master", type=Path, default=DEF_MASTER)
    p.add_argument("--r1-master", type=Path, default=DEF_R1_MASTER)
    p.add_argument("--blacklist", type=Path, default=DEF_BLACKLIST)
    p.add_argument("--hictk", type=Path, default=DEF_HICTK)
    p.add_argument("--stage", default="all", choices=["all", "copy", "extract", "manifest"])
    p.add_argument("--samples", default="", help="comma-separated AtlasID subset")
    p.add_argument("--workers", type=int, default=8)
    p.add_argument("--gzip-level", type=int, default=6)
    p.add_argument("--overwrite", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    return p.parse_args()


# ----------------------------------------------------------------------------------------
# partition
# ----------------------------------------------------------------------------------------

def partition(args) -> tuple[list[str], list[str], list[str]]:
    """Returns (copy, extract, skip) AtlasID lists. Their union is the whole r2 master."""
    import polars as pl

    m = pl.read_csv(args.master, infer_schema_length=5000)
    allids = set(m["AtlasID"].to_list())

    blacklist = {l.strip() for l in open(args.blacklist) if l.strip()}
    have_r1 = {p.name.split("_")[0] for p in args.r1_trans.glob("*_trans.tsv")}
    no_trans = set(m.filter(pl.col("Included_Trans_Contacts") != "Yes")["AtlasID"].to_list())

    copy = (allids & have_r1) - blacklist - no_trans
    extract = allids - copy - no_trans
    skip = no_trans

    assert len(copy) + len(extract) + len(skip) == len(allids), "partition is not exact"

    # Cross-check the blacklist against an independent signal, so a stale blacklist cannot
    # quietly let a changed map through as a copy. Cheap, and it is the whole basis for
    # trusting the copied half.
    if args.r1_master.exists():
        r1 = pl.read_csv(args.r1_master, infer_schema_length=5000)
        j = (r1.select("AtlasID", pl.col("total_cis_contacts").cast(pl.Float64).alias("c1"))
               .join(m.select("AtlasID", pl.col("total_cis_contacts").cast(pl.Float64).alias("c2")),
                     on="AtlasID", how="inner"))
        changed = set(j.filter(pl.col("c1") != pl.col("c2"))["AtlasID"].to_list())
        leaked = changed & copy
        print(f"  blacklist cross-check: {len(changed)} samples changed cis contacts, "
              f"{len(changed & blacklist)} of them blacklisted")
        if leaked:
            print(f"  ERROR: {len(leaked)} changed samples are in the COPY set and would be "
                  f"mislabelled: {sorted(leaked)}", file=sys.stderr)
            raise SystemExit(2)
    else:
        print(f"  WARNING: {args.r1_master} absent; blacklist not cross-checked",
              file=sys.stderr)

    return sorted(copy), sorted(extract), sorted(skip)


# ----------------------------------------------------------------------------------------
# workers
# ----------------------------------------------------------------------------------------

def _md5(path: Path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _run(job) -> dict:
    """Worker for both stages. Returns a manifest row (or an error row)."""
    atlas_id, origin, src, dest, hictk, level, overwrite = job
    t0 = time.time()
    dest = Path(dest)
    if dest.exists() and not overwrite:
        return {"AtlasID": atlas_id, "status": "skip"}

    q = shlex.quote
    if origin == "copied":
        producer = f"cat {q(src)}"
    else:
        producer = f"{q(hictk)} dump --resolution {RESOLUTION} --trans-only --join {q(src)}"

    tmp = dest.with_suffix(".gz.tmp")
    # shlex.quote, not repr: the awk program spans several lines, and repr() escapes those
    # newlines into literal backslash-n, which awk reads as a stray backslash and rejects.
    # shlex.quote wraps in single quotes and leaves real newlines alone.
    #
    # pipefail so a hictk failure is not masked by awk and gzip exiting 0 on empty input --
    # that would write a valid, empty .gz and report success.
    cmd = (f"set -o pipefail; {producer} | awk {q(AWK)} | gzip -{level} > {q(str(tmp))}")
    r = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True)

    if r.returncode != 0:
        tmp.unlink(missing_ok=True)
        return {"AtlasID": atlas_id, "status": f"FAILED rc={r.returncode}",
                "err": (r.stderr or "")[-300:]}

    stats = [l for l in r.stderr.splitlines() if l.startswith("STATS")]
    if not stats:
        tmp.unlink(missing_ok=True)
        return {"AtlasID": atlas_id, "status": "FAILED no stats", "err": r.stderr[-300:]}
    _, n, kept, cis, dropped, badcols = stats[-1].split("\t")
    n, kept, cis, dropped, badcols = map(int, (n, kept, cis, dropped, badcols))

    # A cis row on either path means the producer is not doing what it claims: the r1 dumps
    # contain none, and --trans-only cannot emit one. Malformed rows likewise.
    if cis or badcols:
        tmp.unlink(missing_ok=True)
        return {"AtlasID": atlas_id, "status": f"FAILED cis={cis} badcols={badcols}"}
    if kept == 0:
        tmp.unlink(missing_ok=True)
        return {"AtlasID": atlas_id, "status": "FAILED empty output"}

    tmp.replace(dest)
    return {"AtlasID": atlas_id, "origin": origin, "status": "ok",
            "rows": kept, "rows_in": n, "dropped_contig": dropped,
            "bytes_gz": dest.stat().st_size, "md5": _md5(dest),
            "seconds": round(time.time() - t0, 1)}


def run_stage(args, name: str, jobs: list, out: Path) -> tuple[int, list[dict]]:
    import multiprocessing as mp
    from concurrent.futures import ProcessPoolExecutor

    if args.dry_run:
        print(f"  would {name} {len(jobs)} samples")
        return 0, []

    ok = skipped = failed = 0
    rows: list[dict] = []
    started = time.time()
    n = len(jobs)

    # spawn, not fork: polars is live in the parent from partition(), and forking a process
    # with an active rayon pool gives children threads that do not exist.
    with ProcessPoolExecutor(max_workers=args.workers,
                             mp_context=mp.get_context("spawn")) as pool:
        for i, res in enumerate(pool.map(_run, jobs, chunksize=1), start=1):
            st = res.get("status")
            if st == "ok":
                ok += 1
                rows.append(res)
                if i % 25 == 0 or i == n:
                    rate = i / max(1e-9, time.time() - started)
                    print(f"  [{i:>4}/{n}] {res['AtlasID']} {res['rows']:>9,} rows "
                          f"{res['seconds']:5.1f}s | eta {(n-i)/max(1e-9,rate)/60:5.1f} min")
            elif st == "skip":
                skipped += 1
            else:
                failed += 1
                print(f"  [{i:>4}/{n}] {res['AtlasID']} !! {st} {res.get('err','')}",
                      file=sys.stderr)

    print(f"\n  {name}: {ok} written, {skipped} skipped, {failed} failed "
          f"in {(time.time()-started)/60:.1f} min")
    return failed, rows


# ----------------------------------------------------------------------------------------

def main() -> int:
    args = parse_args()
    out = args.out

    for p in (args.r1_trans, args.mcool_dir, args.master, args.blacklist):
        if not p.exists():
            print(f"missing input: {p}", file=sys.stderr)
            return 1
    if not args.hictk.exists():
        print(f"hictk not found at {args.hictk}", file=sys.stderr)
        return 1
    if not args.dry_run:
        out.mkdir(parents=True, exist_ok=True)

    print(f"r1 trans   : {args.r1_trans}")
    print(f"r2 mcools  : {args.mcool_dir}")
    print(f"destination: {out}\n")

    print("[partition]")
    copy, extract, skip = partition(args)
    print(f"  copy    {len(copy):>5}\n  extract {len(extract):>5}\n  skip    {len(skip):>5}"
          f"   (Included_Trans_Contacts != Yes)")

    subset = {s.strip() for s in args.samples.split(",") if s.strip()}
    if subset:
        copy = [s for s in copy if s in subset]
        extract = [s for s in extract if s in subset]
        print(f"  restricted to {len(copy)} copy + {len(extract)} extract by --samples")

    # every mcool the extract stage needs must resolve before anything is written
    missing = [s for s in extract if not (args.mcool_dir / f"{s}.mcool").exists()]
    if missing:
        print(f"  ERROR: {len(missing)} source mcools do not resolve: {missing[:5]}",
              file=sys.stderr)
        return 1
    print(f"  all {len(extract)} source mcools resolve")

    failed = 0
    rows: list[dict] = []

    if args.stage in ("all", "copy"):
        print(f"\n[copy] {len(copy)} samples, {args.workers} workers")
        jobs = [(s, "copied", str(args.r1_trans / f"{s}_trans.tsv"),
                 str(out / f"{s}_trans.tsv.gz"), str(args.hictk), args.gzip_level,
                 args.overwrite) for s in copy]
        f, r = run_stage(args, "copy", jobs, out)
        failed += f; rows += r

    if args.stage in ("all", "extract"):
        print(f"\n[extract] {len(extract)} samples, {args.workers} workers")
        jobs = [(s, "extracted", str(args.mcool_dir / f"{s}.mcool"),
                 str(out / f"{s}_trans.tsv.gz"), str(args.hictk), args.gzip_level,
                 args.overwrite) for s in extract]
        f, r = run_stage(args, "extract", jobs, out)
        failed += f; rows += r

    if args.stage in ("all", "manifest") and not args.dry_run:
        import polars as pl
        print("\n[manifest]")
        if args.stage == "manifest":
            # rebuild from disk rather than from this run's results
            rows = []
            for s in copy + extract:
                p = out / f"{s}_trans.tsv.gz"
                if p.exists():
                    rows.append({"AtlasID": s,
                                 "origin": "copied" if s in set(copy) else "extracted",
                                 "rows": None, "rows_in": None, "dropped_contig": None,
                                 "bytes_gz": p.stat().st_size, "md5": _md5(p),
                                 "seconds": None})
        if rows:
            df = pl.DataFrame(rows).drop("status", strict=False).sort("AtlasID")
            df.write_csv(out / "manifest.tsv", separator="\t")
            print(f"  wrote manifest.tsv ({df.height} rows)")
            tot = df["bytes_gz"].sum()
            print(f"  store size: {tot/2**30:.1f} GiB")
            if "dropped_contig" in df.columns and df["dropped_contig"].dtype != pl.Null:
                d = df["dropped_contig"].sum()
                print(f"  rows dropped by the contig filter (chrM etc): {d:,}")
        with open(out / "skipped.txt", "w") as fh:
            fh.write("\n".join(skip) + "\n")
        print(f"  wrote skipped.txt ({len(skip)} samples with no trans upstream)")

    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
