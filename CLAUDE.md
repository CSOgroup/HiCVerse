# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What is hicVerse

A cohort-scale Hi-C data platform integrating ~1000 public datasets (ENCODE, 4DN, NCBI) standardized to hg38. The stack is FastAPI + Polars (backend) + Angular 21 (frontend), deployed via Docker Compose behind Traefik. Hi-C contacts live in one Delta Lake table (Parquet files on S3-compatible object storage) for analytical queries; .mcool maps (on the same storage) feed HiGlass and downloads.

---

## Commands

### Backend (chromapi)

Run locally (requires `DATA_ROOT` and related env vars):
```bash
cd chromapi
DATA_ROOT=/data JOBS_DIR=/data/jobs uvicorn main:app --host 0.0.0.0 --port 12000 --reload
```

TypeScript type-check (from `frontend/`):
```bash
npx tsc --noEmit
```

### Frontend (Angular)

```bash
cd frontend
npm start          # ng serve — dev server on :4200, proxies /api to backend
npm run build      # production build → dist/atlas-ang/browser/
npm test           # unit tests (@angular/build:unit-test)
```

### Docker (full stack)

```bash
# Dev environment (reads .env.dev)
docker compose --env-file .env.dev up --build

# Production (always with the prod override and the monitoring profile)
docker compose -f docker-compose.yml -f docker-compose.prod.yml --profile monitoring --env-file .env.prod up -d --build
```

---

## Architecture

### Backend (`chromapi/`)

**Entry point:** `main.py` — FastAPI app, mounts all routers under `/api/v1/`, loads state on startup via `lifespan`.

**State (`state.py`):** Singleton `AppState` loaded once at startup into memory:
- `M_main` — master metadata DataFrame (all samples, ~1000 rows)
- `BIN_TABLES` — genomic bin definitions per resolution (`10kbp`, `50kbp`, `100kbp`)
- `PROM_LOOKUP`, `PROM_TO_CHROM` — promoter→bin mappings
- `SAMPLE_TO_ID` / `ID_TO_SAMPLE` — AtlasID ↔ ChromAPI_ID mappings

**Config (`config.py`):** All paths and limits live here. Key variables:
- `CONTACTS_DB` — the contact Delta table (local path or `s3://…/contacts/pq_db_ice`, values ICE + cooltools O/E); `CONTACTS_VERSION` pins a release version; `CONTACTS_SAMPLES` is its sample-block lookup (see `docs/data-conventions.md` §3)
- `SUB_PQ` — subcompartment (Calder) parquets: `{SUB_PQ}/{resolution}/{chrom}.parquet` — one
  file per chromosome holding all samples (`AtlasID` is a *column*, not a path level); see
  `_chrom_path()` in `services/subcomp.py`. Only `10kbp` and `50kbp` exist — `routers/compartments.py`
  types the resolution as `Literal["10kbp","50kbp"]`, unlike the 3-way `SUPPORTED_RESOLUTIONS`.
- `EXPECTED_DB` — packed cooltools expected per resolution (`expected_<res>.parquet`, `decay_autosomes_<res>.parquet`),
  the source of `/contacts/decay` and `/contacts/expected`; with `USE_S3` it defaults to `s3://…/releases/r2.0/contacts/expected`
- `META_DIR` (lookups, bin tables, master) and optional `META_URI` (served metadata tables on S3)
- `MAX_PIXEL_QUERY_SIZE` (default: the atlas size, `ATLAS_SIZE`) and `MAX_GROUP_SAMPLES` (= the same, in `services/common.py`)
- `DOWNLOADS_EMBARGO` / `EXPORTS_EMBARGO` (env, default off) — hold back file downloads / bulk exports until publication; gated routes answer 403 (`core/embargo.py`), the UI reads `GET /api/v1/site/config`
- `MAX_REGION_SIZE_BY_RESOLUTION` — per-resolution region size caps

**Contact table (Delta Lake):**
One Delta table, partitioned `resolution=/chrom=/lineage=` (lineage = slug of `AtlasCellLineage` at build time).
Columns: `ChromAPI_ID, BinID1, BinID2, dist, raw_count, balanced, oe, grp`. Values use neutral names;
the normalisation (ICE in release 2) is recorded in the table description. Inside each file rows are
sorted by `(grp, dist, BinID1, ChromAPI_ID)`, `grp` being the sample's lineage x cell type x disease
block, so cohort queries prune partitions, files and row groups. All reads go through
`services/contacts.scan_contacts(resolution, chrom, ids)`, which adds the lineage / grp / ID filters
from the sample-block lookup (loaded into `state.ID_TO_LINEAGE` / `state.ID_TO_GRP`).

**Router → Service pattern:** Each router (`routers/*.py`) handles HTTP, validates, and delegates to `services/*.py`. Key services:
- `services/common.py` — `filter_group_samples()` (metadata filter → AtlasID list), shared utilities
- `services/contacts.py` — the contact table: `scan_contacts()`, `table()`, `normalization()`
- `services/region.py` — `query_region_contacts()`, `aggregate_region_contacts()` — region-level Hi-C
- `services/promoters.py` — `query_promoter_contacts()`, `query_promoter_contact_profile()`, `query_promoter_sample_heatmap()`
- `services/subcomp.py` — `aggregate_rank_profile()`, `fetch_subcomp_chrom()` for Calder compartment rank data
- `services/decay.py` — contact decay P(s) per sample and per group from the packed expected tables (`/contacts/decay`)

**Async pattern:** CPU-bound Polars work runs in `run_in_threadpool(lambda: ...)` to avoid blocking the event loop.

**S3 support:** `USE_S3=1` switches `CONTACTS_DB` to `s3://` (delta-rs reads it with `CONTACTS_STORAGE_OPTIONS`); Calder parquets still use `POLARS_S3_OPTIONS` with `pl.scan_parquet()`.

---

### Frontend (`frontend/src/app/`)

Angular 21 **standalone components** throughout — no NgModules — and **zoneless** change detection: plain fields changed in callbacks do not re-render, so all reactive state uses the Signals API (`signal()`, `computed()`, `linkedSignal()`). Pages are lazy-loaded routes (`app.routes.ts`): home, about, collection (browse), visualize, igv-view, hic-viewer (HiGlass), query-export, not-found.

**Main visualization page:** `pages/visualization/visualization.ts` — the primary interactive page. Contains all signals for filters, query state, and results. Key patterns:
- `combineLatest` + `takeUntilDestroyed` + `debounceTime` for auto-reloading profiles when filters change
- Filter signals (`atlasCellLineage`, `diseaseType`, etc.) drive `selectedSampleCount` via a metadata HTTP call
- Profiles are arrays of result objects stored in signals (`rpProfiles`, `l1Profiles`, `profiles`)

**D3 components** (all in `components/`):
- `promoter-heatmap` — per-sample log₂ O/E heatmap, annotation bars (lineage/cellType/disease/organ), palette toggle + range slider
- `promoter-profile-chart` — line chart of mean promoter contact profiles
- `region-compare` — split square contact matrix (Group A upper / Group B lower), diff mode (A−B), palette toggle + range slider
- `rank-profile` — line + shaded area chart for Calder compartment rank across chromosomal bins

All D3 components follow the same pattern: `OnChanges` + `AfterViewInit`, `@ViewChild('chart')` div, `draw()` clears `el.innerHTML` and repaints from scratch on every change.

**Color conventions:**
- Disease annotation: cancer/tumor → `#ef4444` (red), healthy/normal/control → `#22c55e` (green), others → rotating palette
- Missing/null cells → `#6b7280` (gray-500)
- HiCverse custom palette: violet `#5b21b6` → white → orange `#ff4500`
- Group labels: `#a78bfa` (violet), `#f9a8d4` (pink)

**API prefix:** All backend calls use `/api/v1/` — proxied to `:12000` in dev, routed by Traefik in production.

---

### Services & Infrastructure

| Service | Port | Purpose |
|---|---|---|
| traefik | 80/443 (dev: 8080) | Reverse proxy — `/api` → chromapi, `/hg` → higlass-api, `/` → frontend; TLS, rate limits, gzip |
| chromapi | 12000 | FastAPI backend |
| frontend | 80 (nginx) | Compiled Angular SPA |
| redis | 6379 | Celery broker (noeviction) |
| redis-cache | — | Response cache + rate-limit counters (allkeys-lru; never the broker) |
| celery-worker | — | Async export jobs |
| celery-interactive | — | Interactive query jobs (`interactive` queue) |
| higlass-api | — | Hi-C tile server (self-built from higlass-server; reads .mcool from S3) |
| prometheus, grafana, redis-exporter, celery-exporter, cadvisor | 127.0.0.1 only | Monitoring (`--profile monitoring`) |

**Data root structure (local mode):**
```
/data/
  pq_db_ice/                                                # Hi-C contacts (Delta table)
  pq_db_ice_sample_blocks.parquet                           # its sample -> lineage / grp lookup
  parquet_calder/{resolution}/{chrom}.parquet               # Calder ranks (AtlasID is a column)
  hv_metadata/                         # META_DIR
    MasterTable_full_metadata.csv      # master sample metadata
    lookup_tables/                     # JSON lookups loaded at startup
    bin_tables/bins_{res}.tsv
```
