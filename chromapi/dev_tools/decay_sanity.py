"""Sanity + timing for services/decay.py against a local EXPECTED_DB (dev tool, not shipped logic).

Compares the endpoint's slopes for 10 maps with the exploratory analysis (per_map.parquet: s20_200k and
s200k_1M from the 10 kb expected, the rest from 100 kb; same pooling: chr1-22, d >= 2 bins) and times
P(s) + slopes for every sample per resolution.

    EXPECTED_DB=<dir> python dev_tools/decay_sanity.py <per_map.parquet> <AtlasID_to_chromAPI.json>
"""
import json
import sys
import time

import polars as pl

from services import decay

IDS = ["SCA00774", "SCA00240", "SCA00471", "SCA00002", "SCA00221", "SCA00786", "SCA00317", "SCA00424",
       "SCA00134", "SCA00481"]
ref = pl.read_parquet(sys.argv[1]).filter(pl.col("AtlasID").is_in(IDS))
all_ids = sorted(json.load(open(sys.argv[2])))
worst = 0.0
for res, keys in (("10kbp", ["s20_200k", "s200k_1M"]), ("100kbp", ["s200k_2M", "s2_10M", "s10_50M"])):
    sl = decay.slopes(decay.p_of_s(decay.pooled(IDS, res), res))
    for r in ref.iter_rows(named=True):
        for k in keys:
            d = abs(sl[r["AtlasID"]][k] - r[k]); worst = max(worst, d)
print(f"max |slope difference| vs exploratory analysis (10 maps): {worst:.2e}")
for res in ("100kbp", "50kbp", "10kbp"):
    t = time.time()
    ps = decay.p_of_s(decay.pooled(all_ids, res), res)
    sl = decay.slopes(ps); cv = decay.curves(ps, 10)
    print(f"{res}: {len(sl)} samples, {ps.height} distances, P(s)+slopes+curves in {time.time() - t:.1f} s")
