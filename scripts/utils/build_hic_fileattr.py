#!/usr/bin/env python3
"""Regenerate the .hic file-attribute table by reading the .hic files themselves.

Counterpart of build_mcool_fileattr.py, with the same columns, so the two tables can be
compared directly:

  AtlasID | AvailableResolutions | Normalizations | NormalizationsAllRes | Chromosomes |
  ChromSizes | NormQueryResolution

The previous table came from meta_build_fileInfo.sh, which asked hictk for normalisations
at one resolution (50 kb) only. A normalisation present at some resolutions and not others
was then reported wrongly either way, and each hictk call re-reads the file's index -- 5-17 s
per call over NFS, ~90 s per file across all resolutions.

This reads the header (resolutions, chromosomes) and the normalisation-vector index, which
records every (type, chromosome, unit, bin size) that has a vector. A file costs a few small
reads.

Don't validate this against `hictk dump -t normalizations --resolution R`: for .hic that
lists the normalisations in the *file*, whatever R is. On SCA00186 it reports KR at 50 kb,
where `hictk dump --balance KR --resolution 50000` fails ("unable to read KR") -- KR exists
there only at 10 kb. Check a disputed resolution with --balance instead.
Format: https://github.com/aidenlab/hic-format (versions 8 and 9).

Columns follow build_mcool_fileattr.py: `Normalizations` is the union over BP resolutions,
`NormalizationsAllRes` the intersection (safe to offer at any resolution), and
NormQueryResolution the resolution nearest 50 kb. Chromosomes are in the file's own order,
without juicer's "All" pseudo-chromosome.

    python3 scripts/utils/build_hic_fileattr.py --dry-run
    python3 scripts/utils/build_hic_fileattr.py -o data/release2/metadata/master/file_info/MasterTable_hic_fileAttr.tsv
"""
import argparse
import struct
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import polars as pl

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SRC = ROOT / "data/release2/maps/master_hic"
DEFAULT_MASTER = ROOT / "data/hv_metadata/MasterTable_full_metadata.csv"
DEFAULT_OUT = ROOT / "data/release2/metadata/master/file_info/MasterTable_hic_fileAttr.tsv"
PREFERRED_NORM_RES = 50_000
PSEUDO_CHROMS = {"all", "ALL", "All"}


def fmt_resolution(n: int) -> str:
    """5000 -> 5kbp, 2500000 -> 2.5Mbp -- the spelling both tables use."""
    return f"{n / 1e6:g}Mbp" if n >= 1_000_000 else f"{n / 1e3:g}kbp"


class Reader:
    def __init__(self, fh):
        self.f = fh

    def _unpack(self, fmt):
        size = struct.calcsize(fmt)
        data = self.f.read(size)
        if len(data) != size:
            raise EOFError("unexpected end of file")
        return struct.unpack("<" + fmt, data)[0]

    def i32(self):
        return self._unpack("i")

    def i64(self):
        return self._unpack("q")

    def string(self):
        out = bytearray()
        while (b := self.f.read(1)) not in (b"\0", b""):
            out += b
        return out.decode("utf-8", "replace")

    def skip(self, n):
        self.f.seek(n, 1)


def read_attributes(path: Path) -> dict:
    with open(path, "rb") as fh:
        r = Reader(fh)
        if fh.read(4) != b"HIC\0":
            raise ValueError("not a .hic file")
        version = r.i32()
        if version not in (8, 9):
            raise ValueError(f"unsupported .hic version {version}")
        footer = r.i64()
        r.string()                                   # genome id
        nvi_pos = 0
        if version >= 9:
            nvi_pos = r.i64(); r.i64()               # norm-vector index position/length
        for _ in range(r.i32()):                     # attributes
            r.string(); r.string()
        chroms = []
        for _ in range(r.i32()):
            name = r.string()
            length = r.i64() if version >= 9 else r.i32()
            chroms.append((name, length))
        resolutions = sorted(r.i32() for _ in range(r.i32()))

        # The normalisation-vector index. v9 headers point straight at it; v8 has no pointer,
        # so walk the footer: master index, expected values, normalised expected values,
        # then the index. (On the current files, all v9, both routes give identical indexes.)
        if nvi_pos > 0:
            fh.seek(nvi_pos)
        else:
            fh.seek(footer)
            r.i64() if version >= 9 else r.i32()    # footer byte count
            for _ in range(r.i32()):                 # master index
                r.string(); r.i64(); r.i32()
            nval = (lambda: r.i64()) if version >= 9 else (lambda: r.i32())
            vsize = 4 if version >= 9 else 8         # float32 (v9) or float64 (v8)
            for _ in range(r.i32()):                 # expected-value vectors
                r.string(); r.i32()
                r.skip(nval() * vsize)
                r.skip(r.i32() * (4 + vsize))       # chromosome scale factors
            for _ in range(r.i32()):                 # normalised expected-value vectors
                r.string(); r.string(); r.i32()
                r.skip(nval() * vsize)
                r.skip(r.i32() * (4 + vsize))
        per_res = {res: set() for res in resolutions}
        for _ in range(r.i32()):                     # normalisation-vector index
            norm = r.string(); r.i32(); unit = r.string(); bin_size = r.i32()
            r.i64(); r.i64() if version >= 9 else r.i32()
            if unit == "BP" and bin_size in per_res:
                per_res[bin_size].add(norm)

    names = [(n, l) for n, l in chroms if n not in PSEUDO_CHROMS]
    sets = [per_res[res] for res in resolutions]
    union = sorted(set().union(*sets))
    everywhere = sorted(set.intersection(*sets)) if sets else []
    norm_res = min(resolutions, key=lambda x: (abs(x - PREFERRED_NORM_RES), x))
    return {
        "AtlasID": path.stem,
        "AvailableResolutions": ",".join(fmt_resolution(x) for x in resolutions),
        "Normalizations": ",".join(union) or "NONE",
        "NormalizationsAllRes": ",".join(everywhere) or "NONE",
        "Chromosomes": ",".join(n for n, _ in names),
        "ChromSizes": ",".join(f"{n}:{l}" for n, l in names),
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

    atlas_ids = pl.read_csv(args.master, infer_schema_length=0)["AtlasID"].to_list()
    paths, absent = [], []
    for a in atlas_ids:
        p = args.src / f"{a}.hic"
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
        old = pl.read_csv(args.out, separator="\t", infer_schema_length=0)
        j = old.join(out.with_columns(pl.col("NormQueryResolution").cast(pl.Utf8)),
                     on="AtlasID", how="inner", suffix="_new")
        print(f"\ndiff against {args.out.name} ({j.height} shared samples):")
        for col in ("AvailableResolutions", "Normalizations", "NormalizationsAllRes",
                    "Chromosomes", "ChromSizes", "NormQueryResolution"):
            if col not in old.columns:
                print(f"  {col:<22}   new column")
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


if __name__ == "__main__":
    main()
