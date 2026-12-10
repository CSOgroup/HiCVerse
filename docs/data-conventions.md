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
enough to be a column in every contact row and because it orders the contact table
(§3). The legacy cohort assigned it densely in AtlasID order; the current release assigns it in blocks
by lineage so a cohort's rows sit together, which leaves gaps (0–4400 for 1040
samples).

Its one authority is `lookup_tables/AtlasID_to_chromAPI.json`. It is **not**
metadata and appears in no metadata file: the current release's master once carried a copy that
disagreed with the map for all 1040 samples, and because the two numberings
overlapped in range the metadata join matched the wrong row instead of failing —
samples came back under other samples' names. chromapi derives the column from the
map at load (`state._derive_chromapi_ids`), and it is stripped from `/metadata/*`
responses and from exports: it is reassigned whenever the database is rebuilt, so
a stored one silently means a different sample next release. **AtlasID is the
stable public identifier.**

A new assignment invalidates the contact table's layout, so the map and the
contact table are regenerated together.

**FullAtlasEntry** is the verbose human-readable name:

```
<Source_ID>_<SampleName>_<SampleType>_<AssayType>_<Genome>_<HealthStatus>
```

Legacy-cohort map filenames use a shortened form:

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

**Releases.** The *legacy cohort* (794 samples, KR-normalised, served by the platform's earlier
version; folder `release1/`) is frozen. The *current release* (1,040 samples, ICE + cooltools O/E;
folder and table tag `r2.0`) is the one described in the HiCVerse paper, where it is called the
**first release**: in text written for users, say "first release", never "release 2" or "r2.0".
`r2.0`/`release2` stay as literal folder and file names. The two trees are kept strictly disjoint —
a file belongs to exactly one of them.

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

The current release's curation table carries the curation and provenance blocks (27
columns); the QC block is added by the release build. That column list is a
*positional* row layout — `models/submission.CURATION_COLUMNS` must match the
file's header exactly, because approved submissions are appended by position and a
short row is written without complaint.

---

## 3. The contact table

The current release's contacts are one **Delta Lake table** (`CONTACTS_DB`; deployed at
`s3://<bucket>/contacts/pq_db_ice`), read through delta-rs. It replaced the earlier
KR shard tree (`{PQ_DB}/{resolution}/{chrom}/group_NNN.parquet`, columns `RawCount`,
`BalancedCount`, `KR_OE`). That KR-era Parquet store (`hot/db_parquet_v2`) is **retired**: it is no
longer on object storage and is kept on local disk only as a rollback copy from the Delta cutover
(3 Dec 2026); nothing reads it.

**Normalisation: ICE.** `balanced` is the iteratively corrected (ICE, cis) value from the
`.mcool`, and `oe` is observed / expected computed by cooltools on that ICE matrix. The
`.mcool` `weight` column points to the same cis ICE vector, so maps, tiles and the table
agree. The table description records the normalisation; the API reads it from there
(`services/contacts.normalization()`), not from a setting.

**Layout.** Partitioned `resolution=/chrom=/lineage=` (lineage = slug of
`AtlasCellLineage` at build time). Inside each file rows are sorted by
`(grp, dist, BinID1, ChromAPI_ID)`, where `grp` is the sample's lineage x cell type x
disease block, so a cohort query prunes partitions, files and row groups by statistics.
Queries should always bound `dist`: without it reads are 10-15x slower.

**Schema.** `ChromAPI_ID`, `BinID1`, `BinID2`, `dist`, `raw_count`, `balanced`, `oe`,
`grp`. Value names are neutral on purpose: the normalisation can change between
releases without renaming columns. A null `balanced` / `oe` is a masked bin or a
chromosome that was not balanced; it is not zero contacts. Absent rows are zero contacts
(storage is sparse), which the group medians account for (`services/region.py`).

**Sample lookup.** `<CONTACTS_DB>_sample_blocks.parquet` (`CONTACTS_SAMPLES`) maps each
ChromAPI_ID to its lineage partition and `grp`; it must sit next to the table. Every
read goes through `services/contacts.scan_contacts(resolution, chrom, ids)`, which adds
the lineage / grp / ID filters from it.

**Versions.** `CONTACTS_VERSION` pins the deployed table version, so a later commit
(new samples, a re-encoding) cannot change answers until the pin moves; the response
cache is keyed on it too. Never VACUUM files a deployed pin still needs. A public
release (e.g. r2.0) is one pinned version, recorded with its checksums.

Bin tables (`BinID`, `chrom`, `start`, `end`) and the ID lookups are released with the
table (`releases/<release>/metadata/{bin_tables,lookup_tables}`); the API reads its
copies from `META_DIR`, and they must match the table it reads.

---

## 4. Subcompartments

The API reads Calder ranks from `{SUB_PQ}/{resolution}/{chrom}.parquet` — one
file per chromosome holding **all** samples, with `AtlasID` as a *column*, not a
path level. Schema: `AtlasID`, `chrom`, `start`, `end`, `Rank`.

Only `10kbp` and `50kbp` exist, which is why `routers/compartments.py` types the
resolution as `Literal["10kbp","50kbp"]` rather than using the three-way
`SUPPORTED_RESOLUTIONS`. A missing file is not an error: the fetch helpers in
`services/subcomp.py` return an empty frame and the router answers 404.

The current release's per-sample Calder output was repacked into this flat layout
(`releases/r2.0/compartments/calder/parquet_db`), which is what the API reads.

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
| `USE_S3` | `false` | switches `CONTACTS_DB` and `SUB_PQ` between object storage and local |
| `CONTACTS_DB` | `s3://<bucket>/contacts/pq_db_ice` (S3) / `DATA_ROOT/pq_db_ice` | the contact Delta table (§3) |
| `CONTACTS_VERSION` | — (latest) | pinned table version; set it in production |
| `CONTACTS_SAMPLES` | `<CONTACTS_DB>_sample_blocks.parquet` | sample -> lineage / grp lookup |
| `META_URI` | — | release metadata folder (`s3://<bucket>/releases/<release>/metadata`); served table + `.mcool` manifest, local backup in `META_CACHE_DIR` |
| `S3HV_BUCKET`, `S3HV_ENDPOINT`, `AWS_HV_PROFILE_R` | — | object-storage target and read profile |
| `SUB_PQ` | `s3://<bucket>/releases/r2.0/compartments/calder/parquet_db` (S3) / `DATA_ROOT/parquet_calder` | Calder ranks (§4) |
| `MCOOL_FILE_ATT` | `DATA_ROOT/release1/metadata/master_file_attr/…` | optional mcool attributes |
| `JOBS_DIR` | — (required) | Celery export scratch; nothing here is durable |
| `DATA_VERSION` | `1` | cache-key namespace; bump to invalidate every cached response (the key also carries the contact table and its version) |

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
6. Append the new samples to the contact table (one Delta commit; existing files are
   untouched), push the new files and then the log to object storage, and move
   `CONTACTS_VERSION` to the new version once it is tested. Re-optimise ("recluster") the
   partitions that grew every few batches; a change to existing values (a new
   normalisation) is a full rebuild. Bump `DATA_VERSION` if metadata changed.

A release swap touches four planes that are keyed to each other by AtlasID /
ChromAPI_ID / HiGlass UUID — metadata, contacts, tiles and Calder ranks. Move
them **together**; a half-swap yields blank or mismatched results rather than an
error.
