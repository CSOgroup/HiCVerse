# Format benchmark — cohort region query

Times the same cohort question against the three formats a user could ask it of:

| Arm | Reads | Library |
|---|---|---|
| `cooler` | per-sample `.mcool` | `cooler` |
| `straw` | per-sample `.hic` | `hicstraw` |
| `parquet` | the hicVerse contact DB (`pq_db/{res}/{chrom}/group_NNN.parquet`) | `polars` |
| `duckdb` | the same shards, same predicate | `duckdb` |

The two store arms are a control. Each format above is read through its **reference
implementation**, while the store is read through **general-purpose** columnar engines.
If Polars and DuckDB perform alike, the speed comes from the layout — cohort-sharded,
distance-sorted row groups — not from the choice of engine. Both are pinned to 4
threads and materialise the same columns; DuckDB does not get to aggregate in SQL.
The `duckdb` arm runs only where duckdb is installed (`--arms` defaults to the
available engines); `hV_pipeline` lacks it, so use a venv layered on top of it:

```bash
$PY -m venv --system-site-packages venv && venv/bin/pip install duckdb
```

**The question:** for a cohort of N samples, return every raw intra-chromosomal pixel
in a square region (chr7, starting at 50 Mb), upper triangle, as one table. This is
what chromAPI's region query does; the Parquet arm uses the predicate from
`chromapi/services/region.py::_scan_region_data`.

Library-level on purpose — it measures the storage engines, not HTTP, auth or S3.
`POLARS_MAX_THREADS=4` matches production.

## Equivalence before speed

Every configuration is checked before it counts: per sample, all three arms must return
the same pixel count and raw total, or the run aborts. Timings of different answers are
meaningless. This doubles as a round-trip check that the DB holds what the source files
hold.

## Grid

- 10 kb at 1 and 2 Mb; 50 kb at 5 and 10 Mb (the API's per-resolution region caps and
  one below)
- N = 1, 10, 50, 100, 150, 250
- Cohort kind:
  - *lineage*: the lowest-ID members of the largest lineage. These are contiguous IDs,
    so few shards.
  - *random*: redrawn every repeat.

  The `shards` column is the lineage-ordering ablation.
- 5 repeats

## Run

```bash
PY=/mnt/ndata/karol/micromamba/envs/hV_pipeline/bin/python   # cooler + hicstraw + polars
$PY format_benchmark.py --smoke     # N=1,10 @ 50kb 5Mb, 2 repeats — a few minutes
$PY format_benchmark.py             # full grid — hours; run in tmux
$PY format_benchmark.py --res 50kbp --n 10 100 --cohort random   # a slice
```

Outputs land in `results/` (gitignored): `raw_<stamp>.csv` has one row per arm × config ×
repeat; `summary_<stamp>.md` holds medians and speed-ups relative to Parquet.

## Caveats — read before quoting a number

- **Only samples with both formats on the same local filesystem as the DB are used.**
  On this host the release-1 `.hic` originals resolve to an NFS mount (`/mnt/pdata`).
  Timing straw over the network against local mcools and Parquet would measure the
  network. That leaves 283 of 1040 samples. The lineage pool is Lymphoid (157 samples,
  3 shards at 50 kb). Above 157 the *lineage* cohort falls back to the N lowest IDs and
  is labelled `contiguous` — a lowest-ID run spanning neighbouring lineages.
  At 10 kb: lineage 5 / 6 shards vs random 14 / 22 at N = 100 / 150, but only 17 vs 23
  at N = 250, because 250 is most of the 283-sample pool and nothing is very scattered. `--allow-network`
  overrides this, but label the result as NFS.
- **The page cache is not dropped** (that needs root). `first_s` is the first repeat
  (the coldest available) and `median_s` covers the rest. Random cohorts are redrawn per
  repeat so they are not pure cache hits; lineage cohorts are fixed and *will* be warm
  after repeat 0.
- **Each arm runs in a spawned child process**, so peak RSS is per arm. Use spawn, not
  fork: forking after Polars has started its thread pool deadlocks the child.
- Production queries add HTTP, auth and an S3 hop on top of the Parquet arm. The
  August load test (`scripts/loadtest/`) covers that path.
