# Measuring what the ChromAPI_ID assignment scheme buys

Group files are chosen by `ChromAPI_ID // group_size`
(`chromapi/services/common.py:grouped_parquet_path`), so how IDs are assigned decides how
many shards a cohort query has to open. Release 1 assigned them in AtlasID order; release 2
assigns them in lineage order, padded to block boundaries, so a lineage's samples land in
as few shards as possible.

These scripts measure the difference against the real object store.

## Bytes are measured, not modelled

`byteproxy.py` is a counting TCP proxy in front of the S3 endpoint. It forwards verbatim —
SigV4 signs the Host header, so anything that rewrites it makes the server recompute a
different signature — and tallies both directions. Point `S3HV_ENDPOINT` (or the scripts'
`STORAGE`) at it and every byte polars pulls is counted.

```bash
python3 scripts/bench/byteproxy.py 18080 18081 &     # data port, control port
AWS_PROFILE=hicverse-r python3 scripts/bench/bench_placement.py
```

Bytes read are reproducible to the byte across runs; wall time varies by ~30% on the same
query. Report bytes.

## bench_placement.py — the clean experiment

Same database, same region, same query, run twice: once over the IDs of one lineage (packed
by the release-2 assignment) and once over the same number of IDs drawn at random (the
scatter an AtlasID-ordered assignment produces). Identical data and identical compression,
so the only variable is placement.

Measured on `hot/db_parquet_v2`, chr22 10kbp, a 2 Mb window (the region cap):

| lineage | n | shards | bytes read | scattered / packed |
|---|---|---|---|---|
| Muscle | 20 | 1 vs 14 | 64 MB vs 1387 MB | **21.6x** |
| Myeloid | 32 | 1 vs 20 | 94 MB vs 1794 MB | **19.1x** |
| Cardiac | 58 | 2 vs 26 | 222 MB vs 2428 MB | **11.0x** |
| Glial+Neural | 93 | 3 vs 27 | 384 MB vs 2456 MB | **6.4x** |
| Lymphoid | 293 | 6 vs 31 | 656 MB vs 2687 MB | **4.1x** |
| Epithelial | 354 | 10 vs 32 | 933 MB vs 2691 MB | **2.9x** |

The gain is largest for small and mid-sized cohorts, because a shard read for one wanted
sample out of 50 wastes ~98% of what it pulls. It shrinks as the cohort approaches the whole
database, where every shard is worth opening either way.

## bench_scheme.py — the real before/after, and why it understates

Runs the same query against `hot/db_parquet` (release 1) and `hot/db_parquet_v2` (release 2)
using each release's own ID map, over samples addressable in both. Across nine lineages:
117 shards -> 21, 4042 MB -> 2443 MB, 10.5s -> 6.8s.

That 1.7x is *not* the placement effect. The two databases hold different data: release 2
has 12% fewer rows per sample and compresses 51% smaller per sample (7.61 GB / 794 samples
against 6.61 GB / 1040 for chr22 at 10kbp, common columns only). It also pads, so its shards
are smaller and more numerous — 36 files of ~180 MB against 16 of ~500 MB. Both effects move
the number, in opposite directions, and neither is placement.

Use `bench_placement.py` for the claim and this one for the end-to-end context.

## Caveat on the schemas

Release 1 carries `band_id` and `band_bucket` as stored columns and release 2 does not, so
both scripts project only the seven columns the two have in common. Otherwise the comparison
would be measuring a schema difference. (The API derives those two columns now — see
`services/common.py:band_expressions`.)
