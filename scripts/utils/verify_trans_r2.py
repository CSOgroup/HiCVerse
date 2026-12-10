#!/usr/bin/env python3
"""Check a release-2 trans store built by build_trans_r2.py.

The store is assembled from two different producers -- gzipped copies of the release-1 dumps,
and fresh hictk extractions -- so the defect worth hunting is not a crash but a silent format
divergence between the two halves. Everything here is aimed at that.

    1  completeness   every non-skipped sample has a file; nothing extra is present
    2  integrity      gzip -t passes; 7 columns; non-empty
    3  content rules  no cis rows, no chrM, no non-canonical contigs, 1 Mbp bin boundaries
    4  copied half    equals the r1 source with chrM removed, byte for byte
    5  extracted half re-running hictk on a *copied* sample reproduces the stored file exactly,
                      which is what proves the two halves are interchangeable
    6  plausibility   stored row counts track total_trans_contacts in the master

Usage:
    python3 scripts/utils/verify_trans_r2.py --out data/release2/trans_contact
"""
from __future__ import annotations

import argparse
import gzip
import os
import random
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
R1_TRANS = REPO / "data/release1/trans_contact"
MCOOL    = REPO / "data/release2/maps/master_mcool"
MASTER   = REPO / "data/release2/metadata/master/MasterTable_full_metadata.csv"
HICTK    = Path(os.environ.get("HICTK") or shutil.which("hictk") or "hictk")   # hictk binary: $HICTK or PATH
CANON    = {f"chr{i}" for i in range(1, 23)} | {"chrX", "chrY"}


def head_rows(path: Path, n: int = 200_000):
    with gzip.open(path, "rt") as fh:
        for i, line in enumerate(fh):
            if i >= n:
                break
            yield line.rstrip("\n").split("\t")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--n-samples", type=int, default=8)
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()
    random.seed(a.seed)
    import polars as pl

    out = a.out
    man = pl.read_csv(out / "manifest.tsv", separator="\t", infer_schema_length=5000)
    skipped = {l.strip() for l in open(out / "skipped.txt") if l.strip()}
    m = pl.read_csv(MASTER, infer_schema_length=5000)
    bad = 0

    # -- 1 completeness ------------------------------------------------------------
    print("[completeness]")
    on_disk = {p.name.replace("_trans.tsv.gz", "") for p in out.glob("*_trans.tsv.gz")}
    expected = set(m["AtlasID"].to_list()) - skipped
    print(f"  master {m.height} | skipped {len(skipped)} | expected {len(expected)} | "
          f"on disk {len(on_disk)}")
    for label, s in (("missing", expected - on_disk), ("unexpected", on_disk - expected)):
        if s:
            print(f"  !! {label}: {len(s)} e.g. {sorted(s)[:5]}", file=sys.stderr); bad += 1
    if set(man["AtlasID"].to_list()) != on_disk:
        print("  !! manifest does not match the files on disk", file=sys.stderr); bad += 1
    counts = man.group_by("origin").len()
    print(f"  by origin: {dict(zip(counts['origin'], counts['len']))}")

    probe = random.sample(sorted(on_disk), min(a.n_samples, len(on_disk)))

    # -- 2/3 integrity and content rules -------------------------------------------
    print("\n[integrity + content rules]")
    for sid in probe:
        p = out / f"{sid}_trans.tsv.gz"
        if subprocess.run(["gzip", "-t", str(p)], capture_output=True).returncode != 0:
            print(f"  !! {sid}: gzip -t failed", file=sys.stderr); bad += 1; continue
        ncol = cis = noncanon = offgrid = n = 0
        for f in head_rows(p):
            n += 1
            if len(f) != 7: ncol += 1; continue
            if f[0] == f[3]: cis += 1
            if f[0] not in CANON or f[3] not in CANON: noncanon += 1
            if int(f[1]) % 1_000_000 or int(f[4]) % 1_000_000: offgrid += 1
        flags = [k for k, v in (("cols", ncol), ("cis", cis), ("noncanon", noncanon),
                                ("offgrid", offgrid)) if v]
        print(f"  {sid}: {n:,} rows checked | {'clean' if not flags else '!! ' + str(flags)}")
        if flags: bad += 1

    # -- 4 copied half round-trips --------------------------------------------------
    print("\n[copied half vs release-1 source]")
    copied = man.filter(pl.col("origin") == "copied")["AtlasID"].to_list()
    for sid in random.sample(copied, min(4, len(copied))):
        src = R1_TRANS / f"{sid}_trans.tsv"
        cmd = (f"diff <(zcat {out / f'{sid}_trans.tsv.gz'}) "
               f"<(grep -v -P '\\tchrM\\t|^chrM\\t' {src}) | head -4")
        r = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True)
        if r.stdout.strip():
            print(f"  !! {sid}: differs beyond chrM\n{r.stdout[:300]}", file=sys.stderr); bad += 1
        else:
            print(f"  {sid}: identical to r1 minus chrM")

    # -- 5 the two halves are the same thing ----------------------------------------
    print("\n[cross-producer check: re-extract a copied sample]")
    sid = random.choice(copied)
    cmd = (f"set -o pipefail; {HICTK} dump --resolution 1000000 --trans-only --join "
           f"{MCOOL / f'{sid}.mcool'} | awk -F'\\t' "
           f"'$1~/^chr([0-9]+|X|Y)$/&&$4~/^chr([0-9]+|X|Y)$/' "
           f"| diff - <(zcat {out / f'{sid}_trans.tsv.gz'}) | head -4")
    r = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True)
    if r.stdout.strip():
        print(f"  !! {sid}: hictk output differs from the copied file\n{r.stdout[:300]}",
              file=sys.stderr); bad += 1
    else:
        print(f"  {sid}: hictk re-extraction reproduces the copied file exactly")
        print("  => copied and extracted halves are interchangeable")

    # -- 6 plausibility --------------------------------------------------------------
    print("\n[row counts vs master]")
    if "rows" in man.columns and man["rows"].dtype != pl.Null:
        import numpy as np
        j = man.join(m.select("AtlasID", "total_trans_contacts"), on="AtlasID")
        x = j["rows"].to_numpy().astype(float)
        y = j["total_trans_contacts"].cast(pl.Float64).to_numpy()
        ok = ~(np.isnan(x) | np.isnan(y))
        print(f"  corr(stored rows, total_trans_contacts) = {np.corrcoef(x[ok], y[ok])[0,1]:.3f}"
              f"   over {ok.sum()} samples")
        empty = j.filter(pl.col("rows") == 0)
        if empty.height:
            print(f"  !! {empty.height} files have zero rows", file=sys.stderr); bad += 1

    print(f"\n{'FAILED' if bad else 'all checks passed'}{f' ({bad} problems)' if bad else ''}")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
