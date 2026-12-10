"""Measure what the two ChromAPI_ID assignment schemes cost on S3.

Same samples, same region, same query — only the id->shard mapping differs:

  release 1  ids in AtlasID order, dense          hot/db_parquet/10kbp/chr22
  release 2  ids in lineage order, block-padded   hot/db_parquet_v2/10kbp/chr22

Bytes are measured, not modelled: every request goes through a counting TCP proxy
(byteproxy.py) that forwards to the endpoint verbatim, so SigV4 still verifies.

Caveat worth carrying into any write-up: the two databases hold different data (release 2
is a re-harmonisation), and release 2's padding makes its shards smaller and more numerous
- 36 files of ~180 MB against 16 of ~500 MB for chr22 at 10kbp. So "files touched" flatters
release 2 and "bytes read" is the honest number.
"""
import os
import json, socket, sys, time
from pathlib import Path

import polars as pl

ROOT = Path("/mnt/ndata/karol/hicVerse/data")
BUCKET = os.environ["S3HV_BUCKET"]          # the HiCVerse bucket (same variable as chromapi/config.py)
PROXY = "http://127.0.0.1:18080"
CTL = ("127.0.0.1", 18081)
GROUP_SIZE = 50          # 10kbp
RES, CHROM = "10kbp", "chr22"
BIN_MIN, BIN_MAX = 284000, 284199   # 2 Mb, the 10kbp region cap
# The columns the two databases have in common. Release 2 dropped band_id and
# band_bucket, which release 1 carries — projecting the union would make the comparison
# a schema difference rather than a placement one (and fails outright on release 2).
COLUMNS = ["BinID1", "BinID2", "dist",
           "RawCount", "BalancedCount", "KR_OE", "ChromAPI_ID"]

STORAGE = {"endpoint_url": PROXY, "profile": "hicverse-r"}


def counters(reset=False):
    s = socket.create_connection(CTL, timeout=10)
    s.sendall(b"reset\n" if reset else b"read\n")
    out = s.makefile().readline().split()
    s.close()
    return tuple(int(x) for x in out)


def paths(db, ids):
    return sorted({
        "s3://%s/hot/%s/%s/%s/group_%03d.parquet" % (BUCKET, db, RES, CHROM, i // GROUP_SIZE)
        for i in ids
    })


def run(db, ids, max_dist):
    counters(reset=True)
    t = time.time()
    df = (
        pl.scan_parquet(paths(db, ids), storage_options=STORAGE)
        .filter(
            pl.col("ChromAPI_ID").is_in(ids)
            & (pl.col("BinID1") >= BIN_MIN) & (pl.col("BinID1") <= BIN_MAX)
            & (pl.col("BinID2") >= BIN_MIN) & (pl.col("BinID2") <= BIN_MAX)
            & (pl.col("dist") <= max_dist)
        )
        .select(COLUMNS)
        .collect()
    )
    wall = time.time() - t
    req, down, up = counters()
    return len(paths(db, ids)), wall, down, req, df.height


def main():
    r1 = json.loads((ROOT / "release1/metadata/lookup_tables/AtlasID_to_chromAPI.json").read_text())
    r2 = json.loads((ROOT / "parquet_database/lookup_tables_new/AtlasID_to_chromAPI.json").read_text())
    master = pl.read_csv(ROOT / "release2/metadata/master/MasterTable_full_metadata.csv",
                         infer_schema_length=5000)
    max_dist = BIN_MAX - BIN_MIN

    print("region chr22:%d-%d @%s (%d bins), samples addressable in both releases\n"
          % (BIN_MIN, BIN_MAX, RES, BIN_MAX - BIN_MIN + 1))
    hdr = ("%-16s %5s | %5s %8s %9s %5s | %5s %8s %9s %5s | %6s"
           % ("lineage", "n", "files", "wall", "read", "conns",
              "files", "wall", "read", "reqs", "bytes"))
    print(hdr); print("-" * len(hdr))
    print("%-16s %5s | %-30s | %-30s |" % ("", "", "  release 1 (AtlasID order)", "  release 2 (lineage order)"))
    print("-" * len(hdr))

    totals = [0, 0.0, 0, 0, 0.0, 0]
    for lineage in sys.argv[1:]:
        atlas = [a for a in master.filter(pl.col("AtlasCellLineage") == lineage)["AtlasID"]
                 if a in r1 and a in r2]
        if not atlas:
            print("%-16s  no shared samples" % lineage); continue
        f1, w1, b1, q1, rows1 = run("db_parquet", [r1[a] for a in atlas], max_dist)
        f2, w2, b2, q2, rows2 = run("db_parquet_v2", [r2[a] for a in atlas], max_dist)
        print("%-16s %5d | %5d %7.2fs %8.1fMB %5d | %5d %7.2fs %8.1fMB %5d | %5.1fx"
              % (lineage, len(atlas), f1, w1, b1 / 1e6, q1, f2, w2, b2 / 1e6, q2,
                 b1 / b2 if b2 else 0))
        totals[0] += f1; totals[1] += w1; totals[2] += b1
        totals[3] += f2; totals[4] += w2; totals[5] += b2
    print("-" * len(hdr))
    print("%-16s %5s | %5d %7.2fs %8.1fMB %5s | %5d %7.2fs %8.1fMB %5s | %5.1fx"
          % ("TOTAL", "", totals[0], totals[1], totals[2] / 1e6, "",
             totals[3], totals[4], totals[5] / 1e6, "",
             totals[2] / totals[5] if totals[5] else 0))


main()
