#!/usr/bin/env python3
"""Regenerate the mcool file-attribute table by reading the .mcool files themselves.

The table describes files, so the files are the authority. The copy shipped on
2026-09-03 was written before the 73 reharmonised samples were rebuilt on 09-04 and
described their .hic inputs instead: 25 chromosomes including chrM, and juicer's
KR/SCALE/VC/VC_SQRT. The mcools that actually exist have 24 chromosomes, no chrM, and
cooler's GW_ICE/ICE/weight. Anything derived from that table — including the columns
state.load() now joins onto the master — inherited the error.

Reads headers only (chroms, bin dataset names, the resolution list), so it is metadata
round trips rather than a data scan: ~1040 files in a couple of minutes over CIFS.

    python3 scripts/utils/build_mcool_fileattr.py --dry-run
    python3 scripts/utils/build_mcool_fileattr.py -o data/release2/metadata/master/file_info/MasterTable_mcool_fileAttr.tsv
"""
import argparse
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import h5py
import polars as pl

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SRC = ROOT / "nasdcsr/D1c/higlass_db/prod_db/data/media/mcool"
DEFAULT_MASTER = ROOT / "data/release2/metadata/master/MasterTable_full_metadata.csv"
DEFAULT_OUT = ROOT / "data/release2/metadata/master/file_info/MasterTable_mcool_fileAttr.tsv"

# Structural bin columns. Whatever else lives in bins/ is a normalisation vector.
STRUCTURAL = {"chrom", "start", "end"}

# Normalisation vectors are not guaranteed at every resolution — 52 of the 1040 files
# carry one at some resolutions and not others (usually KR/SCALE/VC only at the finest).
# `Normalizations` is therefore the UNION across resolutions, which is what the shipped
# table meant; reading a single resolution instead makes 51 samples look like they lost
# normalisations they never lost.
#
# The union on its own is a trap for a caller, though — it advertises KR for a file that
# only has KR at 10kbp — so `NormalizationsAllRes` carries the intersection: the ones
# safe to offer at any resolution. NormQueryResolution names the resolution the API reads
# a vector at (nearest to 50kbp), which is 50000 for every current file.
PREFERRED_NORM_RES = 50_000


def fmt_resolution(n: int) -> str:
    """5000 -> 5kbp, 2500000 -> 2.5Mbp — the spelling the shipped table used."""
    return f"{n / 1e6:g}Mbp" if n >= 1_000_000 else f"{n / 1e3:g}kbp"


def read_attributes(path: Path) -> dict:
    with h5py.File(path, "r") as h:
        resolutions = sorted(int(r) for r in h["resolutions"].keys())
        per_res = [
            {k for k in h["resolutions"][str(r)]["bins"].keys() if k not in STRUCTURAL}
            for r in resolutions
        ]
        # Nearest to 50kbp rather than "50kbp or bust": a file whose finest bin is
        # coarser than that still has normalisations worth naming.
        norm_res = min(resolutions, key=lambda r: (abs(r - PREFERRED_NORM_RES), r))

        # Chromosomes in the file's own order, not sorted. That order is the cooler's,
        # it determines bin ordering, and 33 of the current files are lexicographic
        # (chr1, chr10, chr11, ...) rather than karyotypic — normalising it here would
        # hide a real difference between samples.
        g = h["resolutions"][str(resolutions[-1])]
        names = [n.decode() if isinstance(n, bytes) else str(n) for n in g["chroms"]["name"][:]]
        lengths = [int(v) for v in g["chroms"]["length"][:]]

    union = sorted(set().union(*per_res))
    everywhere = sorted(set.intersection(*per_res))

    return {
        "AtlasID": path.stem,
        "AvailableResolutions": ",".join(fmt_resolution(r) for r in resolutions),
        "Normalizations": ",".join(union),
        "NormalizationsAllRes": ",".join(everywhere),
        "Chromosomes": ",".join(names),
        "ChromSizes": ",".join(f"{n}:{l}" for n, l in zip(names, lengths)),
        "NormQueryResolution": norm_res,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", type=Path, default=DEFAULT_SRC)
    ap.add_argument("--master", type=Path, default=DEFAULT_MASTER)
    ap.add_argument("-o", "--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--jobs", type=int, default=16)
    ap.add_argument("--dry-run", action="store_true",
                    help="scan and diff against the existing table, write nothing")
    args = ap.parse_args()

    atlas_ids = pl.read_csv(args.master, infer_schema_length=5000)["AtlasID"].to_list()
    paths, absent = [], []
    for a in atlas_ids:
        p = args.src / f"{a}.mcool"
        (paths if p.exists() else absent).append(p if p.exists() else a)

    print(f"source {args.src}\nscanning {len(paths)} of {len(atlas_ids)} samples", flush=True)
    if absent:
        print(f"NOT FOUND ({len(absent)}): {absent[:10]}", flush=True)

    rows, failed = [], []

    def scan(p):
        try:
            return read_attributes(p)
        except Exception as exc:
            failed.append((p.stem, f"{type(exc).__name__}: {exc}"))
            return None

    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        for i, row in enumerate(pool.map(scan, paths), 1):
            if row:
                rows.append(row)
            if i % 200 == 0:
                print(f"  {i}/{len(paths)}", flush=True)

    if failed:
        print(f"\nFAILED to read {len(failed)}:")
        for a, e in failed[:20]:
            print(f"  {a}  {e}")

    out = pl.DataFrame(rows).sort("AtlasID")

    if args.out.exists():
        old = pl.read_csv(args.out, separator="\t", infer_schema_length=5000)
        j = old.join(out, on="AtlasID", how="inner", suffix="_new")
        print(f"\ndiff against {args.out.name} ({j.height} shared samples):")
        for col in ("AvailableResolutions", "Normalizations", "NormalizationsAllRes",
                    "Chromosomes", "ChromSizes", "NormQueryResolution"):
            if f"{col}_new" not in j.columns:
                continue
            changed = j.filter(pl.col(col) != pl.col(f"{col}_new"))
            print(f"  {col:<22} {changed.height:>5} changed")
            if changed.height:
                r = changed.row(0, named=True)
                print(f"      e.g. {r['AtlasID']}")
                print(f"        was: {str(r[col])[:90]}")
                print(f"        now: {str(r[f'{col}_new'])[:90]}")

    if args.dry_run:
        print("\n(dry run — nothing written)")
        return
    if failed:
        sys.exit("refusing to write a partial table while reads are failing")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    out.write_csv(args.out, separator="\t")
    print(f"\nwrote {args.out}  ({out.height} rows)")


main()
