# HiCVerse frontend

The web interface of [HiCVerse](https://hicverse.unil.ch): an Angular 21 single-page app that talks to
chromAPI (`/api/v1`) and embeds HiGlass (`/hg`).

## Stack

- Angular 21, **standalone components** (no NgModules) and **zoneless** change detection: reactive state is
  held in signals (`signal()`, `computed()`, `linkedSignal()`); plain fields changed in callbacks do not
  re-render.
- D3 for the charts (`src/app/components/`), HiGlass loaded lazily (`higlass-embed`), an IGV-style genome
  browser written for HiCVerse (`genome-browser`).
- Pages are lazy-loaded routes (`src/app/app.routes.ts`): home, about, collection, visualize, igv-view,
  hic-viewer, query-export, not-found.

## Develop

```bash
npm ci
npm start        # ng serve on :4200; proxy.conf.json forwards /api and /hg to a running backend
```

Point the proxy at a local stack (`docker compose --env-file .env.dev up`) or at another chromAPI.

## Build and test

```bash
npm run build    # production build -> dist/atlas-ang/browser/ (served by nginx in the frontend image)
npm test         # unit tests (@angular/build:unit-test)
npx tsc --noEmit -p tsconfig.app.json   # type-check only
```

CI (`.github/workflows/ci-frontend.yml`) runs the build on every pull request that touches `frontend/`.

## Main pieces

| Path | What |
|---|---|
| `pages/home` | landing page with the atlas overview (canvas star plot) |
| `pages/browse` | Collection: filter samples, download maps / CALDER tracks, manifest |
| `pages/visualization` | Visualize: region compare, promoter profiles and heatmaps, compartment rank |
| `pages/igv-view` | genome browser with subcompartment tracks of several samples |
| `pages/higlass-viewer` | HiGlass view of any map |
| `pages/chromapi` | Query & export: region / chromosome / loop exports as Parquet |
| `components/region-compare`, `promoter-heatmap`, `promoter-profile-chart`, `rank-profile` | D3 charts |
| `services/` | typed clients for chromAPI (metadata, query jobs, HiGlass API) |
