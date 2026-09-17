# hicVerse data conventions

The naming, keying and layout rules the atlas depends on. `data/` is gitignored, so
these conventions are not derivable from anything in the repository — this file is
where they live.

Scope: **conventions and contracts**, not an inventory. Sizes, host paths and
which tree currently sits where are operational state and are deliberately not
recorded here; they rot faster than they can be maintained.

---

## 1. Identity

**AtlasID (`SCA#####`)** is the primary key for a sample. Every downstream
artefact — maps, compartment calls, features, parquet rows — is keyed by it.

Files named after the source accession are raw provenance artefacts. Files named
`SCA#####.*` are the canonical ID-keyed view, and are normally symlinks into the
accession-named originals rather than copies or renames.

**ChromAPI_ID** is an integer alias of AtlasID. It exists because it is compact
enough to be a column in every contact row and because it drives shard assignment
(§3). Release 1 assigned it densely in AtlasID order; release 2 assigns it by
lineage so a cohort query opens few shards, which leaves gaps (0–4400 for 1040
samples).

Its one authority is `lookup_tables/AtlasID_to_chromAPI.json`. It is **not**
metadata and appears in no metadata file: release 2's master carried a copy that
disagreed with the map for all 1040 samples, and because the two numberings
overlapped in range the metadata join matched the wrong row instead of failing —
samples came back under other samples' names. chromapi derives the column from the
map at load (`state._derive_chromapi_ids`), and it is stripped from `/metadata/*`
responses and from exports: it is reassigned whenever the database is rebuilt, so
a stored one silently means a different sample next release. **AtlasID is the
stable public identifier.**

A new assignment invalidates the existing shard layout, so the map and the
contact database are regenerated together.

**FullAtlasEntry** is the verbose human-readable name:

```
<Source_ID>_<SampleName>_<SampleType>_<AssayType>_<Genome>_<HealthStatus>
```

Release-1 map filenames use a shortened form:

```
<SourceAccession>_<Sample>_<SampleType>_<HealthStatus>.<hic|mcool>
# ENCFF004YZQ_HeartLeftVentricle_Tissue_Healthy.mcool
# 4DNFI176BGDG_Heart-LeftAtrium_Primary_Healthy.mcool
```

`HealthStatus` normalises to `Healthy`, `Cancer` or `Disorder` — anything that is
neither of the first two collapses to `Disorder`.

**Genome:** everything is hg38/GRCh38, lifted where the source was not.
Chromosome naming is unified to `chr1`…`chr22`, `chrX`, `chrY`.

**Resolutions:** `10kbp`, `50kbp`, `100kbp` throughout — except Calder
subcompartments, which exist only at `10kbp` and `50kbp` (§4).

**Releases:** release 1 is the frozen first cohort (794 samples); release 2 is the
current expansion (1042 samples in the curation table, 285 of them new). The two
trees are kept strictly disjoint — a file belongs to exactly one release.

---

## 2. The metadata root

`META_DIR` (default `DATA_ROOT/hv_metadata`) is what production reads. It is
deliberately a *mixture*:

- **Real files** for shared assets (`bin_tables/`, `lookup_tables/`, `colors/`)
  and for anything written at runtime (the curation sink, the updates feed).
- **Relative symlinks** into the active release's frozen metadata for everything
  release-scoped — e.g. `MasterTable_full_metadata.csv → ../release1/metadata/…`.

The point of the split is that **a release cutover is a symlink swap, not a
migration**. The symlinks must stay *relative*: `docker-compose` mounts
`./data:/data`, so an absolute host path resolves on the host and dangles inside
the container.

`META_DIR` is env-overridable — setting `META_DIR=/data/metadata` pins the
pre-reorg layout, which makes a rollback a restart rather than a rebuild. Both
`chromapi` and `celery-worker` need it; the worker reads the same tables.

### Files that must exist

`state.load()` runs a pre-flight check and fails with one message naming every
missing file. Required under `META_DIR`:

| Path | Constant |
|---|---|
| `MasterTable_full_metadata.csv` | `META_MASTER` |
| `MasterTable_HiGlassUUIDs.tsv` | `META_HIGLASS_UUIDS` |
| `bin_tables/bins_{10,50,100}kbp.tsv` | `BIN_TABLES_PATHS` |
| `lookup_tables/chr_to_prom.json` | — |
| `lookup_tables/promoter_lookup_10kbp.json` | — |
| `lookup_tables/AtlasID_to_chromAPI.json` | — |
| `lookup_tables/l1CHARITEintact_lookup_10kbp.json` | — |

Optional, tolerated when absent: the mcool attribute table (`MCOOL_FILE_ATT`,
warns and continues), `updates.json` (feed renders empty), and the curation sink.

### Master table schema

39 columns in three blocks:

- **Identity / curation** — `AtlasID`, `AtlasEntry`, `AtlasSampleGroup`,
  `AtlasSampleType`, `AtlasSampleSubtype`, `AtlasOrgan`, `AtlasGermline`,
  `AtlasCellLineage`, `AtlasCellType`, `AtlasCellSubtype`, `DiseaseType`,
  `CancerType`, `TCGAcode`, `Treatment`, `LabOfOrigin`, `GeneticMod`
- **Provenance / assay** — `Source`, `Hyperlink`, `PaperDOI`, `Assay`, `RE_type`,
  `Proc_Start_Data`, `CalderRunType`, `Included_Trans_Contacts`,
  `balanced_group`
  (`Genome` is retired from collection — everything served is hg38 and
  `InputHicData` records the source assembly. `ChromAPI_ID` is not metadata; see
  §1.)
- **QC** — `total_cis_contacts`, `total_long_range_gt20kb`, `short_long_ratio`,
  `cis_qc`, `trans_total`, `best_ref`, `best_corr`, `failed_chr_list`,
  `chrom_ref_qc`, `calder_qc`, `clusters`, `Resolutions_MCOOL`,
  `Normalizations_MCOOL`

The release-2 curation table carries the curation and provenance blocks (27
columns); the QC block is added by the release build. That column list is a
*positional* row layout — `models/submission.CURATION_COLUMNS` must match the
file's header exactly, because approved submissions are appended by position and a
short row is written without complaint.

---

## 3. Contact sharding

Contacts live at `{PQ_DB}/{resolution}/{chrom}/group_NNN.parquet`, where `PQ_DB`
is either an `s3://` prefix (`USE_S3=yes`, the deployed configuration) or a local
directory. The two layouts are identical below the root.

Samples are bucketed by `ChromAPI_ID // PARQUET_GROUP_SIZE[resolution]`, so a
query loads only the shards holding its sample set:

| Resolution | Samples per shard |
|---|---|
| `100kbp` | 200 |
| `50kbp` | 100 |
| `10kbp` | 50 |

The path is built by `grouped_parquet_path()` in `chromapi/services/common.py` —
use it rather than reimplementing the arithmetic.

**Contact schema.** Key columns `ChromAPI_ID`, `BinID1`, `BinID2`, `dist`,
`band_id`, `band_bucket`; value columns `RawCount`, `BalancedCount`, `KR_OE`.

Bin tables (`BinID`, `chrom`, `start`, `end`) and the JSON lookups exist in two
places: the API reads them from `META_DIR`, while the copies alongside the
contact build are the originals that get synced to object storage with the
contacts. Keep them in step.

---

## 4. Subcompartments

The API reads Calder ranks from `{SUB_PQ}/{resolution}/{chrom}.parquet` — one
file per chromosome holding **all** samples, with `AtlasID` as a *column*, not a
path level. Schema: `AtlasID`, `chrom`, `start`, `end`, `Rank`.

Only `10kbp` and `50kbp` exist, which is why `routers/compartments.py` types the
resolution as `Literal["10kbp","50kbp"]` rather than using the three-way
`SUPPORTED_RESOLUTIONS`. A missing file is not an error: the fetch helpers in
`services/subcomp.py` return an empty frame and the router answers 404.

**Forward note.** The release-2 Calder output uses a *different* layout —
per-sample directories with a richer schema (`subcomp_tree`, `8subcomp`,
`comp_rank`). Pointing the API at release 2 therefore needs either a repack into
the flat `{res}/{chrom}.parquet` form or a change to `services/subcomp.py`. This
is the one place where the release-2 data is not drop-in.

---

## 5. Where the backend reads from

`chromapi/config.py` is authoritative — everything derives from `DATA_ROOT` and
`META_DIR`, and every path is env-overridable, so repointing a deployment is
configuration rather than a code change. Do not mirror the resolved paths here;
they have gone stale twice already.

The variables worth knowing:

| Variable | Default | Purpose |
|---|---|---|
| `DATA_ROOT` | — (required) | container mount root; `./data:/data` |
| `META_DIR` | `DATA_ROOT/hv_metadata` | metadata root (§2) |
| `USE_S3` | `false` | switches `PQ_DB` between object storage and local |
| `S3HV_BUCKET`, `S3HV_ENDPOINT`, `AWS_HV_PROFILE_R` | — | object-storage target and read profile |
| `SUB_PQ` | `DATA_ROOT/parquet_calder` | Calder ranks (§4) |
| `MCOOL_FILE_ATT` | `DATA_ROOT/release1/metadata/master_file_attr/…` | optional mcool attributes |
| `JOBS_DIR` | — (required) | Celery export scratch; nothing here is durable |
| `DATA_VERSION` | `1` | cache-key namespace; bump to invalidate every cached response |

`S3HV_BUCKET`, `S3HV_ENDPOINT` and `AWS_HV_PROFILE_R` have **no compose default** —
an absent value expands to empty and object storage fails silently rather than
erroring. Verify them per host.

---

## 6. Adding data

1. Land originals under an accession-named directory grouped by source
   (`4DN` / `ENCODE` / `NCBI` / `other`).
2. Assign an AtlasID in the curation table. `ChromAPI_ID` is not set by hand — the
   release build assigns it and writes `lookup_tables/AtlasID_to_chromAPI.json`.
3. Create the `SCA#####.*` symlink view rather than renaming originals — the view is
   regenerated idempotently, so rebuilding it is always safe. The `Symlink_*.sh` helpers
   that used to produce it were retired from the repo; recover them from git history if
   the old behaviour is needed.
4. Keep release trees disjoint (§1).
5. Derived per-sample features go under `<release>/features/<feature>/`, one file
   or directory per AtlasID. Cohort-wide products go under `<release>/processed/`.
6. Rebuild contacts into shards, sync them to object storage, then bump
   `DATA_VERSION` so the API response cache is invalidated.

A release swap touches four planes that are keyed to each other by AtlasID /
ChromAPI_ID / HiGlass UUID — metadata, contacts, tiles and Calder ranks. Move
them **together**; a half-swap yields blank or mismatched results rather than an
error.
