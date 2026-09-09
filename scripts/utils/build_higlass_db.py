#!/usr/bin/env python3
"""Build a fresh HiGlass tileset DB for release 2.

The live DB holds exactly the release-1 set (794 cooler + 794 beddb). Release 2 has
1040 samples, each needing a cooler tileset for the contact map and a beddb tileset
for the Calder subcompartments. This registers all 2080 into a new sqlite and writes
the AtlasID -> uuid table that chromapi joins onto the master.

Three things are deliberate.

**Deterministic uuids.** ingest_tileset.py:33 is `uid = uid or slugid.nice()`, so
--uid overrides it. Release 1 took random slugids and had to harvest them back out of
sqlite afterwards, which means any rebuild minted different uuids and broke every
saved viewer link. Here the uid is derived from the AtlasID, so ingest is idempotent,
the mapping table is derivable rather than harvested, and a lost DB rebuilds identical.

**No upload.** Release 1 ingested with copies (its rows read `datafile: uploads/...`).
The r2 mcools are 1.4 TB; copying them into a media root is a pointless duplication
before the move to the NAS. --no-upload registers the path instead.

**Container paths.** With --no-upload the filename is resolved relative to MEDIA_ROOT
and the *absolute join* is what lands in the datafile column, verbatim. Ingesting on
the host therefore stores a host path, which breaks the moment this folder is mounted
somewhere else. So paths are rewritten to /data/... after ingest, and verified.

Runs Django in-process rather than shelling out to manage.py 2080 times, which would
spend most of an hour on interpreter startup alone.

Usage:
    python3 scripts/utils/build_higlass_db.py --tilesets data/release2/higlass_tilesets
"""
from __future__ import annotations

import argparse
import hashlib
import os
import sqlite3
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
HGAPI = REPO / "hgapi"
DEF_TS = REPO / "data/release2/higlass_tilesets"
DEF_MASTER = REPO / "data/release2/metadata/master/MasterTable_full_metadata.csv"

# Datafiles are stored RELATIVE to MEDIA_ROOT, exactly as release 1 does
# ("uploads/x.mcool"). Never absolute.
#
# Django resolves a FileField through FileSystemStorage.path(), which calls
# safe_join(MEDIA_ROOT, name) and raises SuspiciousFileOperation for anything
# escaping MEDIA_ROOT -- an absolute path included. Django renders that as a bare
# HTTP 400, so an absolute datafile makes tileset_info return "Bad Request" with no
# message, while /api/v1/tilesets/ still returns 200 and happily lists the row. The
# files therefore live under <media root>/mcool and <media root>/beddb.

COORD_SYSTEM = "hg38"
PROJECT = "HiCVerse_r2"


def uid_for(kind: str, atlas_id: str) -> str:
    """Stable uid. `kind` is m (matrix) or s (subcompartments).

    Short digest rather than the bare id so two tilesets for the same sample cannot
    collide, and so the uid still looks like an opaque token to anything that treats
    it as one — while staying greppable by AtlasID, which release-1's slugids were not.
    """
    digest = hashlib.sha256(f"hicverse-r2:{kind}:{atlas_id}".encode()).hexdigest()[:8]
    return f"hv2{kind}_{atlas_id}_{digest}"


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--tilesets", type=Path, default=DEF_TS,
                   help="folder holding mcool/, beddb/ and the new db.sqlite3")
    p.add_argument("--master", type=Path, default=DEF_MASTER)
    p.add_argument("--samples", default="", help="comma-separated AtlasID subset")
    p.add_argument("--overwrite", action="store_true",
                   help="delete an existing row for a uid instead of skipping it")
    p.add_argument("--dry-run", action="store_true")
    return p.parse_args()


def load_samples(master: Path):
    import polars as pl
    m = pl.read_csv(master, infer_schema_length=5000)
    for col in ("AtlasID", "AtlasEntry"):
        if col not in m.columns:
            raise SystemExit(f"master lacks {col}")
    return m.select("AtlasID", "AtlasEntry").sort("AtlasID").to_dicts()


def main() -> int:
    args = parse_args()
    ts = args.tilesets.resolve()
    mcool_dir, beddb_dir = ts / "mcool", ts / "beddb"

    for d in (ts, mcool_dir, beddb_dir):
        if not d.is_dir():
            print(f"missing directory: {d}", file=sys.stderr)
            return 1

    all_rows = load_samples(args.master)
    subset = {s.strip() for s in args.samples.split(",") if s.strip()}
    # --samples narrows what gets INGESTED, never what gets written to the mapping
    # table: the table describes the whole DB, and a partial run that rewrote it with
    # one row would silently truncate chromapi's join.
    rows = [r for r in all_rows if r["AtlasID"] in subset] if subset else all_rows

    # resolve every input before touching the DB, so a missing file is reported up
    # front rather than half way through a 2080-row ingest
    jobs, missing = [], []
    for r in rows:
        aid = r["AtlasID"]
        mc, bd = mcool_dir / f"{aid}.mcool", beddb_dir / f"{aid}_calder.beddb"
        for kind, path, rel, ftype, dtype in (
            ("m", mc, f"mcool/{aid}.mcool", "cooler", "matrix"),
            ("s", bd, f"beddb/{aid}_calder.beddb", "beddb", "bedlike"),
        ):
            (jobs if path.exists() else missing).append(
                (aid, r["AtlasEntry"], kind, rel, ftype, dtype))

    print(f"tilesets dir : {ts}")
    print(f"samples      : {len(rows)}")
    print(f"to ingest    : {len(jobs)}  (expect {2 * len(rows)})")
    if missing:
        print(f"  MISSING inputs: {len(missing)}", file=sys.stderr)
        for j in missing[:8]:
            print(f"    {j[0]} {j[3]}", file=sys.stderr)
        return 1
    if args.dry_run:
        print("dry run: nothing written")
        return 0

    # ── Django, in-process ────────────────────────────────────────────────────
    os.environ.setdefault("SECRET_KEY", "offline-ingest-not-a-production-key")
    os.environ["HIGLASS_SERVER_BASE_DIR"] = str(ts)
    os.environ["HIGLASS_MEDIA_ROOT"] = str(ts)
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "higlass_server.settings")
    sys.path.insert(0, str(HGAPI))
    import django
    django.setup()
    from tilesets.management.commands.ingest_tileset import ingest
    import tilesets.models as tm

    ok = skipped = failed = 0
    started = time.time()
    for i, (aid, entry, kind, rel, ftype, dtype) in enumerate(jobs, start=1):
        uid = uid_for(kind, aid)
        if tm.Tileset.objects.filter(uuid=uid).exists():
            if not args.overwrite:
                skipped += 1
                continue
            tm.Tileset.objects.filter(uuid=uid).delete()
        try:
            ingest(filename=rel, datatype=dtype, filetype=ftype,
                   coordSystem=COORD_SYSTEM, uid=uid,
                   # carry both: release 1 named by AtlasEntry alone, which is readable
                   # but not greppable by the id everything else keys on
                   name=f"{aid} — {entry}",
                   project_name=PROJECT, no_upload=True)
            ok += 1
        except Exception as exc:
            failed += 1
            print(f"  [FAIL] {aid} {rel}: {type(exc).__name__}: {exc}", file=sys.stderr)
        if i % 200 == 0 or i == len(jobs):
            rate = i / max(1e-9, time.time() - started)
            print(f"  [{i:>5}/{len(jobs)}] {ok} ok, {skipped} skipped, {failed} failed"
                  f"  | eta {(len(jobs)-i)/max(1e-9,rate)/60:5.1f} min")

    print(f"\ningested {ok}, skipped {skipped}, failed {failed} "
          f"in {(time.time()-started)/60:.1f} min")

    # ── host path -> container path ───────────────────────────────────────────
    db = ts / "db.sqlite3"
    con = sqlite3.connect(db)
    host_prefix = str(ts).rstrip("/") + "/"
    n = con.execute(
        "update tilesets_tileset set datafile = substr(datafile, ?) "
        "where datafile like ?",
        (len(host_prefix) + 1, host_prefix + "%"),
    ).rowcount
    con.commit()
    print(f"rewrote {n} datafile paths to be MEDIA_ROOT-relative")

    # Only police rows THIS script owns. Merging into an existing DB is a supported
    # case -- release 1 stores relative `uploads/...` paths, which resolve against
    # MEDIA_ROOT and are correct as they stand. Asserting every row is absolute would
    # fail the merge on rows that were never ours to rewrite.
    bad = con.execute(
        "select count(*) from tilesets_tileset "
        "where uuid like 'hv2%' and (datafile like '/%' or datafile like '%..%')"
    ).fetchone()[0]
    if bad:
        print(f"ERROR: {bad} release-2 rows carry an absolute or escaping datafile; "
              f"Django safe_join rejects those with a bare 400", file=sys.stderr)
        return 2

    foreign = con.execute(
        "select count(*) from tilesets_tileset where uuid not like 'hv2%'"
    ).fetchone()[0]
    if foreign:
        print(f"note: {foreign} pre-existing rows left untouched (other releases)")

    # ── mapping table + manifest ──────────────────────────────────────────────
    import polars as pl
    have = {r[0] for r in con.execute("select uuid from tilesets_tileset")}
    table, manifest = [], []
    for r in all_rows:
        aid, entry = r["AtlasID"], r["AtlasEntry"]
        mu, su = uid_for("m", aid), uid_for("s", aid)
        table.append({"AtlasID": aid, "AtlasEntry": entry,
                      "mcool_UUID": mu if mu in have else None,
                      "subcomp_UUID": su if su in have else None})
        manifest.append({"AtlasID": aid, "kind": "mcool", "uuid": mu,
                         "media_path": f"mcool/{aid}.mcool",
                         "ingested": mu in have})
        manifest.append({"AtlasID": aid, "kind": "subcomp", "uuid": su,
                         "media_path": f"beddb/{aid}_calder.beddb",
                         "ingested": su in have})
    tdf = pl.DataFrame(table)
    tdf.write_csv(ts / "MasterTable_HiGlassUUIDs.tsv", separator="\t")
    pl.DataFrame(manifest).write_csv(ts / "manifest.tsv", separator="\t")

    nulls = tdf.filter(pl.col("mcool_UUID").is_null()
                       | pl.col("subcomp_UUID").is_null()).height
    print(f"wrote MasterTable_HiGlassUUIDs.tsv ({tdf.height} rows, {nulls} with a null uuid)")
    print(f"wrote manifest.tsv ({len(manifest)} rows)")
    return 1 if (failed or nulls) else 0


if __name__ == "__main__":
    raise SystemExit(main())
