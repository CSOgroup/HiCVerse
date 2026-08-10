# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What is hicVerse

A cohort-scale Hi-C data platform integrating ~1000 public datasets (ENCODE, 4DN, NCBI) standardized to hg38. The stack is FastAPI + Polars (backend) + Angular 17 (frontend), deployed via Docker Compose behind Traefik. Hi-C contact data is stored as Parquet for analytical queries and as .hic/.mcool for visualization.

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
npm test           # karma unit tests
```

### Docker (full stack)

```bash
# Dev environment (reads .env.dev)
docker compose --env-file .env.dev up --build

# Production
docker compose --env-file .env.prod up --build -d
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
- `PQ_DB` — root of the contact parquet database (local or `s3://`)
- `SUB_PQ` — subcompartment (Calder) parquets: `{SUB_PQ}/{resolution}/{chrom}.parquet` — one
  file per chromosome holding all samples (`AtlasID` is a *column*, not a path level); see
  `_chrom_path()` in `services/subcomp.py`. Only `10kbp` and `50kbp` exist — `routers/compartments.py`
  types the resolution as `Literal["10kbp","50kbp"]`, unlike the 3-way `SUPPORTED_RESOLUTIONS`.
- `MAX_PIXEL_QUERY_SIZE = 600`, `MAX_GROUP_SAMPLES = 600` (in `services/common.py`)
- `MAX_REGION_SIZE_BY_RESOLUTION` — per-resolution region size caps

**Parquet layout for Hi-C contacts:**
Contacts are sharded into group parquets: `{PQ_DB}/{resolution}/{chrom}/group_{NNN}.parquet`. Samples are assigned to groups via `grouped_parquet_path()` in `services/common.py` using `ChromAPI_ID // group_size`. This allows loading only the relevant shard for a sample set.

**Router → Service pattern:** Each router (`routers/*.py`) handles HTTP, validates, and delegates to `services/*.py`. Key services:
- `services/common.py` — `filter_group_samples()` (metadata filter → AtlasID list), `grouped_parquet_path()`, shared utilities
- `services/region.py` — `query_region_contacts()`, `aggregate_region_contacts()` — region-level Hi-C
- `services/promoters.py` — `query_promoter_contacts()`, `query_promoter_contact_profile()`, `query_promoter_sample_heatmap()`
- `services/subcomp.py` — `aggregate_rank_profile()`, `fetch_subcomp_chrom()` for Calder compartment rank data

**Async pattern:** CPU-bound Polars work runs in `run_in_threadpool(lambda: ...)` to avoid blocking the event loop.

**S3 support:** `USE_S3=1` switches `PQ_DB` to `s3://` and passes `POLARS_S3_OPTIONS` to `pl.scan_parquet()`. Local and S3 paths are handled uniformly via `join_uri()`.

---

### Frontend (`frontend/src/app/`)

Angular 17 **standalone components** throughout — no NgModules. Uses the Signals API (`signal()`, `computed()`) for all reactive state.

**Main visualization page:** `pages/visualization/visualization.ts` — the primary interactive page. Contains all signals for filters, query state, and results. Key patterns:
- `combineLatest` + `takeUntilDestroyed` + `debounceTime` for auto-reloading profiles when filters change
- Filter signals (`atlasCellLineage`, `diseaseType`, etc.) drive `selectedSampleCount` via a metadata HTTP call
- Profiles are arrays of result objects stored in signals (`rpProfiles`, `l1Profiles`, `profiles`)

**D3 components** (all in `components/`):
- `promoter-heatmap` — per-sample log₂ KR OE heatmap, annotation bars (lineage/cellType/disease/organ), palette toggle + range slider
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
| Traefik | 80 (dev: 8080) | Reverse proxy — routes `/api` → chromapi, `/` → frontend |
| chromapi | 12000 | FastAPI backend |
| frontend | 80 (nginx) | Compiled Angular SPA |
| redis | 6379 | Celery broker |
| celery-worker | — | Async export jobs |
| higlass | — | Hi-C tile server (separate data volume) |

**Data root structure (local mode):**
```
/data/
  parquet_database/{resolution}/{chrom}/group_NNN.parquet   # Hi-C contacts
  parquet_calder/{resolution}/{chrom}.parquet               # Calder ranks (AtlasID is a column)
  metadata/
    MasterTable_full_metadata.csv      # master sample metadata
    lookup_tables/                     # JSON lookups loaded at startup
    bin_tables/bins_{res}.tsv
```
