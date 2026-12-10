"""Isolate the placement effect: same database, same data, same compression.

Comparing hot/db_parquet against hot/db_parquet_v2 cannot answer "what does lineage
ordering buy", because the two hold different data — release 2 has 12% fewer rows per
sample and compresses 51% smaller per sample. Any bytes-read difference mixes placement
with re-harmonisation.

So this asks the question inside db_parquet_v2 alone. For each size n, it runs the same
region query twice: once over n samples of one lineage (which lineage ordering packed
together) and once over n samples drawn at random from the whole cohort (the scatter an
AtlasID-ordered assignment produces). Identical database, identical query, identical
compression — the only variable is which shards the requested IDs live in.
"""
import os
import json, random, socket, time
from pathlib import Path

import polars as pl

ROOT = Path("/mnt/ndata/karol/hicVerse/data")
BUCKET = os.environ["S3HV_BUCKET"]          # the HiCVerse bucket (same variable as chromapi/config.py)
CTL = ("127.0.0.1", 18081)
GROUP_SIZE, RES, CHROM = 50, "10kbp", "chr22"
BIN_MIN, BIN_MAX = 284000, 284199
COLUMNS = ["BinID1", "BinID2", "dist", "RawCount", "BalancedCount", "KR_OE", "ChromAPI_ID"]
STORAGE = {"endpoint_url": "http://127.0.0.1:18080", "profile": "hicverse-r"}


def counters(reset=False):
    s = socket.create_connection(CTL, timeout=10)
    s.sendall(b"reset\n" if reset else b"read\n")
    out = s.makefile().readline().split()
    s.close()
    return tuple(int(x) for x in out)


def run(ids):
    paths = sorted({
        "s3://%s/hot/db_parquet_v2/%s/%s/group_%03d.parquet" % (BUCKET, RES, CHROM, i // GROUP_SIZE)
        for i in ids
    })
    counters(reset=True)
    t = time.time()
    n = (
        pl.scan_parquet(paths, storage_options=STORAGE)
        .filter(
            pl.col("ChromAPI_ID").is_in(ids)
            & (pl.col("BinID1") >= BIN_MIN) & (pl.col("BinID1") <= BIN_MAX)
            & (pl.col("BinID2") >= BIN_MIN) & (pl.col("BinID2") <= BIN_MAX)
            & (pl.col("dist") <= BIN_MAX - BIN_MIN)
        )
        .select(COLUMNS)
        .collect()
        .height
    )
    return len(paths), time.time() - t, counters()[1], n


def main():
    ids = json.loads((ROOT / "parquet_database/lookup_tables_new/AtlasID_to_chromAPI.json").read_text())
    master = pl.read_csv(ROOT / "release2/metadata/master/MasterTable_full_metadata.csv",
                         infer_schema_length=5000)
    rng = random.Random(20260909)
    all_ids = sorted(ids.values())

    hdr = ("%-16s %4s | %5s %8s %10s %9s | %5s %8s %10s | %s"
           % ("lineage", "n", "files", "wall", "read", "rows",
              "files", "wall", "read", "scattered/packed"))
    print("db_parquet_v2, chr22:%d-%d @%s — packed (one lineage) vs scattered (random)\n"
          % (BIN_MIN, BIN_MAX, RES))
    print(hdr); print("-" * len(hdr))
    print("%-16s %4s | %-35s | %-27s |" % ("", "", "  packed: IDs from one lineage",
                                           "  scattered: random IDs"))
    print("-" * len(hdr))

    for lineage in ("Muscle", "Myeloid", "Cardiac", "Glial+Neural", "Lymphoid", "Epithelial"):
        atlas = master.filter(pl.col("AtlasCellLineage") == lineage)["AtlasID"].to_list()
        packed = [ids[a] for a in atlas if a in ids]
        if not packed:
            continue
        scattered = rng.sample(all_ids, len(packed))
        f1, w1, b1, rows = run(packed)
        f2, w2, b2, _ = run(scattered)
        print("%-16s %4d | %5d %7.2fs %9.1fMB %9d | %5d %7.2fs %9.1fMB | %.1fx files, %.1fx bytes, %.1fx wall"
              % (lineage, len(packed), f1, w1, b1 / 1e6, rows, f2, w2, b2 / 1e6,
                 f2 / f1, b2 / b1 if b1 else 0, w2 / w1 if w1 else 0))


main()
