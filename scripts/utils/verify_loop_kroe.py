#!/usr/bin/env python3
"""Check a loop-KR_OE extraction produced by extract_loop_kroe.py.

Four things, in increasing order of what they would catch:

1. Shape and column order -- every wide matrix carries exactly the samples.tsv columns in
   samples.tsv order, and its rows are that chromosome's anchors.
2. Row conservation -- each long shard's row count equals an independently recomputed
   inner join against the source parquet, with no duplicate or orphan anchors.
3. Pivot integrity -- per column, the wide non-null count equals the shard's non-null count
   on that chromosome, plus randomly sampled cells compared value by value. This is the
   check that matters: a pivot that misaligns a column produces a matrix that looks
   entirely well-formed and is wrong everywhere.
4. Agreement with release 1 -- for samples in both releases, KR_OE at shared loops. The
   expected disagreement is ~0.1%, the reprocessing delta already established at HOXA1
   (chr7:27,090,000: 1.0578 sample-level vs 1.0567 through the API). Materially more than
   that means the bin mapping is wrong.

Usage:
    python3 scripts/utils/verify_loop_kroe.py --out data/release2/features/master_loops
"""
from __future__ import annotations

import argparse
import glob
import random
import sys
from pathlib import Path

import numpy as np
import polars as pl

SRC = Path("/mnt/pdata/karol/hicVerse/hic_pq_samples/10k")
R1 = Path("data/release1/features/master_loops/by_chrom_parquet_OE")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--n-samples", type=int, default=6,
                    help="samples to check for row conservation / r1 agreement")
    ap.add_argument("--chromosomes", default="chr22,chr7,chr1")
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()
    random.seed(a.seed)

    out = a.out
    cat = pl.read_parquet(out / "loops.parquet")
    smp = pl.read_csv(out / "samples.tsv", separator="\t", infer_schema_length=5000)
    samples = smp["AtlasID"].to_list()
    chroms = [c.strip() for c in a.chromosomes.split(",") if c.strip()]
    probe = random.sample(samples, min(a.n_samples, len(samples)))
    bad = 0

    print(f"catalogue {cat.height:,} loops | {len(samples)} samples\n")

    # -- 1/3: shape, column order, pivot integrity ---------------------------------
    print("[shape + pivot integrity]")
    for chrom in chroms:
        w = out / "wide" / f"{chrom}.parquet"
        if not w.exists():
            print(f"  {chrom}: MISSING", file=sys.stderr); bad += 1; continue
        W = pl.read_parquet(w)
        sub = cat.filter(pl.col("chrom1") == chrom)
        if W.columns != ["anchor_id"] + samples:
            print(f"  {chrom}: !! columns differ from samples.tsv", file=sys.stderr); bad += 1
        if W["anchor_id"].to_list() != sub["anchor_id"].to_list():
            print(f"  {chrom}: !! rows are not this chromosome's anchors", file=sys.stderr); bad += 1
        ids = pl.Series(sub["anchor_id"].to_list())
        cells = 0
        for sid in probe:
            sh = (pl.read_parquet(out / "long" / f"{sid}.parquet")
                    .filter(pl.col("anchor_id").is_in(pl.lit(ids))))
            nn_long = sh.filter(pl.col("KR_OE").is_not_null()).height
            nn_wide = W.height - W[sid].null_count()
            if nn_wide != nn_long:
                print(f"  {chrom} {sid}: !! wide non-null {nn_wide} vs long {nn_long}",
                      file=sys.stderr); bad += 1
            for r in random.sample(range(sh.height), min(3, sh.height)):
                anchor, v = sh["anchor_id"][r], sh["KR_OE"][r]
                w_val = W.filter(pl.col("anchor_id") == anchor)[sid][0]
                cells += 1
                same = ((v is None and w_val is None)
                        or (v is not None and w_val is not None and abs(v - w_val) < 1e-6))
                if not same:
                    print(f"  {chrom} {sid} anchor {anchor}: !! long {v} wide {w_val}",
                          file=sys.stderr); bad += 1
        print(f"  {chrom}: {W.height:,} x {len(samples)} | {len(probe)} column counts "
              f"+ {cells} random cells")

    # -- 2: row conservation --------------------------------------------------------
    print("\n[row conservation]")
    keys = cat.select("anchor_id", "BinID1", "BinID2")
    for sid in probe:
        sh = pl.read_parquet(out / "long" / f"{sid}.parquet")
        indep = (pl.scan_parquet(SRC / f"{sid}_10kbp.parquet")
                   .select("BinID1", "BinID2")
                   .join(keys.lazy(), on=["BinID1", "BinID2"], how="inner")
                   .select(pl.len()).collect().item())
        orphan = sh.join(cat.select("anchor_id"), on="anchor_id", how="anti").height
        dup = sh.height - sh["anchor_id"].n_unique()
        ok = (sh.height == indep) and orphan == 0 and dup == 0
        bad += 0 if ok else 1
        print(f"  {sid}: {sh.height:,} rows | recomputed {indep:,} | orphans {orphan} | "
              f"dups {dup} | {'ok' if ok else '!! MISMATCH'}")

    # -- 4: agreement with release 1 ------------------------------------------------
    print("\n[agreement with release 1]")
    for chrom in chroms:
        files = glob.glob(str(R1 / f"{chrom}_loops" / "*.parquet"))
        if not files:
            print(f"  {chrom}: no release-1 output, skipped"); continue
        r1 = pl.concat([pl.read_parquet(f, columns=["loopID", "AtlasID", "KR_OE"])
                        for f in files]).drop_nulls()
        shared = sorted(set(r1["AtlasID"].unique().to_list()) & set(samples))
        if not shared:
            print(f"  {chrom}: no shared samples, skipped"); continue
        use = shared[:a.n_samples]
        sub = cat.filter(pl.col("chrom1") == chrom).select("anchor_id", "loopID")
        W = pl.read_parquet(out / "wide" / f"{chrom}.parquet", columns=["anchor_id"] + use)
        r2 = (W.unpivot(index="anchor_id", variable_name="AtlasID", value_name="r2")
                .drop_nulls().join(sub, on="anchor_id"))
        j = r1.filter(pl.col("AtlasID").is_in(pl.lit(pl.Series(use)))).join(
            r2, on=["loopID", "AtlasID"], how="inner")
        if not j.height:
            print(f"  {chrom}: no overlapping cells for {use}"); continue
        x = j["KR_OE"].to_numpy().astype(float)
        y = j["r2"].to_numpy().astype(float)
        d = np.abs(x - y) / np.maximum(np.abs(x), 1e-6)
        corr = np.corrcoef(x, y)[0, 1]
        flag = "" if (np.median(d) < 0.02 and corr > 0.999) else "   !! larger than expected"
        print(f"  {chrom}: {j.height:,} cells over {len(use)} samples | median rel diff "
              f"{np.median(d)*100:.3f}%  p95 {np.percentile(d,95)*100:.3f}%  corr {corr:.6f}{flag}")
        if flag:
            bad += 1

    print(f"\n{'FAILED' if bad else 'all checks passed'}"
          f"{f' ({bad} problems)' if bad else ''}")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
