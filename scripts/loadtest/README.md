# chromAPI load test

Baseline latency, concurrency behaviour, and peak memory for the chromAPI query
endpoints. Produces the numbers needed to (a) set Grafana alert thresholds,
(b) tune `chromapi/core/limits.py` (still marked `# tune these later`),
(c) size the container `mem_limit`, and (d) quote a real p95.

## Run

```bash
cd scripts/loadtest
pip install aiohttp            # only dependency

python3 bench.py --smoke                       # 3 scenarios, sanity check
python3 bench.py                               # default sweeps
python3 bench.py --sweep                       # + concurrency sweep (1,2,4,8,16)
python3 bench.py --full --repeats 10           # cohort x region cross product
python3 bench.py --only compare_cohort         # filter by scenario name
python3 bench.py --base-url http://dev-host:8080
```

Outputs land in `results/`:
- `raw_<stamp>.csv` — one row per request
- `summary_<stamp>.md` — latency table + a derived "recommended limits" section

## Target the dev instance

Default is `http://localhost:8080` (the dev API). **Do not benchmark production** —
it lags on features, so the numbers would describe an older codebase.

> ⚠️ **Run this on the dev host, not through an SSH tunnel.** A tunnel adds RTT and
> throttles throughput, so concurrency and throughput numbers would describe the
> tunnel rather than the API — you could see zero 503s simply because requests never
> arrive concurrently, and then tune `HEAVY_QUERY_LIMIT` wrong. If you must run it
> through a tunnel, use the numbers only for *relative* comparison; the
> `control_metadata` scenario quantifies the overhead.

## What it measures

| Axis | Sweep | Straddles |
|---|---|---|
| Cohort size | ~5 / 25 / 100 / 300 / 600 samples | `MAX_GROUP_SAMPLES = 600` |
| Region size | per resolution, up to the cap | `MAX_REGION_SIZE_BY_RESOLUTION` (200 bins) |
| Concurrency | 1, 2, 4, 8, 16 in flight | `HEAVY_QUERY_LIMIT = 2` |

Endpoints: `/metadata` (light control), `regions/compare_groups` (the heavy one),
`promoters/query_promoter_profile`, `promoters/query_promoter_heatmap`,
`compartments/rank_profile`, and `exports/chromosome` (async enqueue).

By default each axis is swept independently (region at a fixed mid cohort, cohort at a
fixed mid region) — cheaper than the cross product and it isolates the variable.
`--full` gives the cross product.

Cohort filters are derived from the **live** `/api/v1/metadata`, not hardcoded, so the
harness stays valid as the atlas grows (794 → ~1050).

Each scenario records a **cold** first-touch request separately from the **warm**
repeats, since first-touch Parquet/page-cache cost is real user experience.

## Reading the results

- **p95 rises with cohort and region size** — expected; the slope is your scaling story.
- **`control_metadata` stays flat** while heavy endpoints are hammered → the heavy
  semaphore is isolating heavy from light traffic (good). If it degrades too, heavy
  queries are starving the event loop.
- **503s in the concurrency sweep** are `run_guarded()` shedding load, not failure.
  The highest concurrency with zero 503s is your candidate `HEAVY_QUERY_LIMIT`.
- **`peak_mb`** scales with cohort × region — this is the OOM signal and the input for
  `mem_limit` (an OOM kill never appears in app metrics; the process just dies).

## Notes

- `scripts/hV_apitest/api_test/` contains older ad-hoc R scripts. The port there is
  right but the paths are stale (`/api/query_promoters_fast`,
  `/api/v1/contacts/region`) — reference only.
- Memory sampling shells out to `docker stats`; if docker isn't reachable it degrades
  gracefully and `peak_mb` is blank.
- `results/` is generated output — consider adding it to `.gitignore`.
