# app/state.py
# app/state.py
"""
Load small static tables into memory on app startup.
"""

import hashlib
import json
import logging
from pathlib import Path

import polars as pl

from config import (
    BIN_TABLES_PATHS,
    QUERY_CHROMOSOMES,
    META_DIR,
    META_MASTER,
    MCOOL_FILE_ATT,
    META_URI,
    META_CACHE_DIR,
    META_HIGLASS_UUIDS,
    LOOKUP_DIR,
)

logger = logging.getLogger(__name__)

# Lookup JSONs load() opens unconditionally — a missing one is fatal, so it belongs in
# the pre-flight check rather than surfacing as a bare FileNotFoundError mid-load.
REQUIRED_LOOKUPS = (
    "chr_to_prom.json",
    "promoter_lookup_10kbp.json",
    "AtlasID_to_chromAPI.json",
    "l1CHARITEintact_lookup_10kbp.json",
)

# Where _check_id_map_consistency() probes the contact database. 100kbp/chr22 is the
# cheapest corner of it: the fewest shards, the smallest files, and only the
# ChromAPI_ID column is read (~2% of the bytes — 0.4 MB per shard, measured).
ID_PROBE_RESOLUTION = "100kbp"
ID_PROBE_CHROM = "chr22"


class AppState:
    def __init__(self):
        self.M_main: pl.DataFrame | None = None
        self.FILE_ATT: pl.DataFrame | None = None
        self.BIN_TABLES: dict[str, pl.DataFrame] = {}

        # Lookup tables
        self.PROM_TO_CHROM: dict = {}
        self.PROM_LOOKUP: dict = {}
        self.SAMPLE_TO_ID: dict = {}
        self.ID_TO_SAMPLE: dict = {}
        self.L1INTACT_LOOKUP: dict = {}

        # Frontend helpers
        self.PROMOTER_GENES: list[str] = []

        # How many master rows shipped a ChromAPI_ID that disagreed with the id map.
        self._stale_chromapi_ids = 0

    def _check_metadata_present(self):
        """Fail with one message naming every missing file, before any of them is read.

        Without this a half-finished metadata move surfaces as a bare FileNotFoundError
        on whichever file happens to be read first, which says nothing about the other
        nine. Deliberately kept inside load() (not at module scope) so importing the app
        stays dataless — CI builds and the contract tests never call load().

        Not checked here: MCOOL_FILE_ATT is optional by design (handled below),
        META_HIGLASS_UUIDS is too (release 2's uids are derived — see _attach_higlass_uids), and
        UPDATES_FILE / SUBMISSIONS_CURATION_CSV are tolerated by their routers.
        """
        required = {
            # With META_URI the master comes from the release store (core/release_meta.py).
            **({} if META_URI else {"META_MASTER": Path(META_MASTER)}),
            **{f"LOOKUP_DIR/{name}": LOOKUP_DIR / name for name in REQUIRED_LOOKUPS},
            **{f"BIN_TABLES[{res}]": Path(p) for res, p in BIN_TABLES_PATHS.items()},
        }
        missing = [f"{label} -> {path}" for label, path in required.items()
                   if not path.exists()]
        if missing:
            raise RuntimeError(
                "Metadata files missing under META_DIR=%s:\n  %s\n"
                "Set META_DIR to the tree that holds them, or finish populating it."
                % (META_DIR, "\n  ".join(missing))
            )

    @staticmethod
    def _derive_higlass_uid(kind: str, atlas_id: str) -> str:
        """Release 2's tileset uid for a sample. `kind` is m (matrix) or s (subcompartments).

        Must stay byte-identical to uid_for() in scripts/utils/build_higlass_db.py, which
        is what actually named the 3668 tilesets in the HiGlass sqlite. The short digest
        rather than the bare AtlasID is so the two tilesets for one sample cannot collide,
        and so the uid still reads as an opaque token — while staying greppable by AtlasID,
        which release 1's random slugids were not.
        """
        digest = hashlib.sha256(
            f"hicverse-r2:{kind}:{atlas_id}".encode()
        ).hexdigest()[:8]
        return f"hv2{kind}_{atlas_id}_{digest}"

    def _attach_higlass_uids(self, master: pl.DataFrame) -> pl.DataFrame:
        """Add mcool_UUID / subcomp_UUID, derived from AtlasID, table only as an override.

        Release 1 needed MasterTable_HiGlassUUIDs.tsv because its uuids were random
        slugids: a lookup was the only way to know a sample's uuid, and the table could
        silently drift from the master with nothing to notice. Release 2's are computed
        from the AtlasID, so the file becomes redundant — verified against the shipped
        release-2 table, all 1040 rows agree.

        The table still wins where it has a value, because release 1's slugids cannot be
        derived and its samples must stay addressable until the UI retires them. Once it
        does, the file can simply be deleted: absence is not an error, and the derived
        uids stand on their own.

        The frontend is untouched by this — browse.ts and higlass-viewer.ts keep reading
        mcool_UUID / subcomp_UUID exactly as before. Deriving in TypeScript instead would
        need Web Crypto's async SHA-256 and would put the scheme in a second language.
        """
        atlas_ids = master["AtlasID"].to_list()
        master = master.with_columns(
            pl.Series(
                "_derived_mcool_UUID",
                [self._derive_higlass_uid("m", a) for a in atlas_ids],
                dtype=pl.String,
            ),
            pl.Series(
                "_derived_subcomp_UUID",
                [self._derive_higlass_uid("s", a) for a in atlas_ids],
                dtype=pl.String,
            ),
        )

        uuid_path = Path(META_HIGLASS_UUIDS)
        if uuid_path.exists():
            master = master.join(
                pl.read_csv(uuid_path, separator="\t")
                .select(["AtlasID", "mcool_UUID", "subcomp_UUID"]),
                on="AtlasID",
                how="left",
            )
            overridden = master.filter(
                pl.col("mcool_UUID").is_not_null()
                & (pl.col("mcool_UUID") != pl.col("_derived_mcool_UUID"))
            ).height
            if overridden:
                # Expected while release 1 is live (its slugids are not derivable) and a
                # red flag afterwards, so say the number rather than swallowing it: a
                # half-finished cutover — release-2 master, release-1 uuid table — shows
                # up here as most of the master being overridden.
                logger.info(
                    "%d of %d samples take their HiGlass uid from %s rather than the "
                    "derived release-2 uid.", overridden, master.height, uuid_path,
                )
        else:
            master = master.with_columns(
                pl.lit(None, dtype=pl.String).alias("mcool_UUID"),
                pl.lit(None, dtype=pl.String).alias("subcomp_UUID"),
            )
            logger.info(
                "No HiGlass uuid table at %s — using derived release-2 uids for all "
                "%d samples.", uuid_path, master.height,
            )

        return master.with_columns(
            pl.coalesce("mcool_UUID", "_derived_mcool_UUID").alias("mcool_UUID"),
            pl.coalesce("subcomp_UUID", "_derived_subcomp_UUID").alias("subcomp_UUID"),
        ).drop("_derived_mcool_UUID", "_derived_subcomp_UUID")

    # Columns lifted verbatim from the mcool file-attribute table onto the master.
    # Deliberately short ones: /metadata/fetch_meta serialises the whole master on every
    # page load (1.75 MB today), and these three add ~175 KB. Chromosomes and ChromSizes
    # would add another 675 KB — a 39% payload increase for reference data a list view
    # never renders — so they stay in FILE_ATT, in memory, for a per-sample lookup.
    #
    # Both normalisation columns, because the difference is actionable: `Normalizations`
    # is the union over a file's resolutions, and for 52 of 1040 samples that advertises
    # something present at only one of them (usually KR/SCALE/VC at the finest bin).
    # `NormalizationsAllRes` is the intersection — what a caller can ask for whatever
    # resolution it picks.
    FILE_ATT_PASSTHROUGH = (
        "AvailableResolutions",
        "Normalizations",
        "NormalizationsAllRes",
        "weight_points_to",     # release manifest only: what bins/weight links to (ICE (cis) in release 2)
    )

    # Everything the master gains here, so the shape does not depend on which release's
    # table happens to be mounted. Absent inputs give nulls, never a missing key.
    FILE_ATT_COLUMNS = FILE_ATT_PASSTHROUGH + (
        "ChromNaming",
        "nChromosomes",
        "hasChrY",
        "hasChrM",
    )

    def _attach_file_attributes(self, master: pl.DataFrame) -> pl.DataFrame:
        """Add the mcool's own properties to the master: normalisations and chromosomes.

        These describe the *file*, not the sample, so they were never in the curated
        master — but they are what tells a user whether a map can be fetched KR-balanced,
        at which resolutions, and under which chromosome names. Joining them at load keeps
        the master canonical and lets the file table be regenerated independently.

        Chromosome naming is summarised rather than passed through. `Chromosomes` is a
        ~250-character list per sample; what a caller acts on is whether the names carry a
        `chr` prefix and whether chrY / chrM are present. Release 2 is uniformly prefixed
        (all 1040), which is itself the answer to a release-1 question — some of its
        inputs were not — and the 73 reharmonised samples are the ones carrying chrM.

        Every column in FILE_ATT_COLUMNS is always added. A missing table, or a release
        whose table lacks a column, yields nulls, so nothing downstream has to test for a
        key that may not exist.
        """
        att = self.FILE_ATT
        have = set(att.columns) if att is not None else set()

        if att is None or "AtlasID" not in have:
            if att is not None:
                logger.warning(
                    "mcool file-attribute table has no AtlasID column (%s) — the master "
                    "gains %s as nulls.", MCOOL_FILE_ATT, ", ".join(self.FILE_ATT_COLUMNS),
                )
            return master.with_columns(
                *(pl.lit(None, dtype=pl.String).alias(c) for c in self.FILE_ATT_PASSTHROUGH),
                pl.lit(None, dtype=pl.String).alias("ChromNaming"),
                pl.lit(None, dtype=pl.UInt32).alias("nChromosomes"),
                pl.lit(None, dtype=pl.Boolean).alias("hasChrY"),
                pl.lit(None, dtype=pl.Boolean).alias("hasChrM"),
            )

        passthrough = [c for c in self.FILE_ATT_PASSTHROUGH if c in have]
        small = att.select(["AtlasID", *passthrough, *(["Chromosomes"] if "Chromosomes" in have else [])])

        if "Chromosomes" in have:
            chroms = pl.col("Chromosomes").str.split(",")
            small = small.with_columns(
                pl.when(pl.col("Chromosomes").str.starts_with("chr"))
                .then(pl.lit("chr"))
                .otherwise(pl.lit("plain"))
                .alias("ChromNaming"),
                chroms.list.len().alias("nChromosomes"),
                chroms.list.eval(pl.element().str.strip_prefix("chr") == "Y")
                .list.any().alias("hasChrY"),
                chroms.list.eval(pl.element().str.strip_prefix("chr").is_in(["M", "MT"]))
                .list.any().alias("hasChrM"),
            ).drop("Chromosomes")
        else:
            small = small.with_columns(
                pl.lit(None, dtype=pl.String).alias("ChromNaming"),
                pl.lit(None, dtype=pl.UInt32).alias("nChromosomes"),
                pl.lit(None, dtype=pl.Boolean).alias("hasChrY"),
                pl.lit(None, dtype=pl.Boolean).alias("hasChrM"),
            )

        missing = [c for c in self.FILE_ATT_PASSTHROUGH if c not in have]
        if missing:
            small = small.with_columns(
                *(pl.lit(None, dtype=pl.String).alias(c) for c in missing)
            )
            logger.info(
                "mcool file-attribute table has no %s — those columns come through null.",
                ", ".join(missing),
            )

        # A join indicator rather than a passthrough column: with a release-1 table that
        # lacks Normalizations, every row of that column is null and the count would
        # claim the whole master is missing from a table that matched all of it.
        small = small.with_columns(pl.lit(True).alias("_in_file_att"))
        out = master.join(small.select(["AtlasID", "_in_file_att", *self.FILE_ATT_COLUMNS]),
                          on="AtlasID", how="left")
        unmatched = out.filter(pl.col("_in_file_att").is_null()).height
        out = out.drop("_in_file_att")
        if unmatched:
            logger.warning(
                "%d of %d samples have no row in the mcool file-attribute table (%s).",
                unmatched, out.height, MCOOL_FILE_ATT,
            )
        return out

    def load(self):
        self._check_metadata_present()

        master_path, manifest = Path(META_MASTER), None
        if META_URI:
            from core import release_meta
            files = release_meta.fetch(META_URI, META_CACHE_DIR)
            master_path = files["tables/hv_metadata_web.tsv"]
            manifest = files["file_attributes/hv_file_attributes_mcool.tsv"]
            logger.info("release metadata from %s (%s)", META_URI, release_meta.STATUS["source"])

        self.M_main = (
            pl.read_csv(master_path, separator="\t" if master_path.suffix == ".tsv" else ",",
                        infer_schema_length=10000)
            .with_columns(
                pl.col(pl.String).str.replace_all(r"[\n\r]+", " ")
            )
            .with_columns(
                pl.col(pl.Float64).fill_null(0)
            )
        ).pipe(self._attach_higlass_uids)

        # Optional: nothing reads FILE_ATT today, so a missing/moved file must not take
        # the whole app down at startup (it did — a relocated table 500'd every endpoint,
        # including the ones that never touch it). Warn and carry on.
        if manifest is not None:
            # Release manifest (lists ';'-separated) mapped onto the columns this attachment always used.
            m = pl.read_csv(manifest, separator="\t", infer_schema_length=0)
            ren = {"resolutions": "AvailableResolutions", "normalizations": "Normalizations",
                   "normalizations_all_resolutions": "NormalizationsAllRes", "chromosomes": "Chromosomes"}
            self.FILE_ATT = m.rename({k: v for k, v in ren.items() if k in m.columns}).with_columns(
                [pl.col(v).str.replace_all(";", ",") for v in ren.values() if v in m.rename(
                    {k: v for k, v in ren.items() if k in m.columns}).columns])
        elif Path(MCOOL_FILE_ATT).exists():
            self.FILE_ATT = pl.read_csv(
                MCOOL_FILE_ATT,
                separator="\t"
            )
        else:
            # Explicitly clear, not just skip: load() can run more than once (see
            # ensure_state_loaded()), and a stale frame from an earlier load would be
            # worse than None.
            self.FILE_ATT = None
            logger.warning(
                "mcool file-attribute table not found at %s — FILE_ATT stays None. "
                "Set MCOOL_FILE_ATT if it has moved.",
                MCOOL_FILE_ATT,
            )

        self.M_main = self._attach_file_attributes(self.M_main)

        self.BIN_TABLES = {
            res: pl.read_csv(
                path,
                separator="\t",
                has_header=False,
                new_columns=["BinID", "chrom", "start", "end"],
            )
            for res, path in BIN_TABLES_PATHS.items()
        }
        self._check_bin_table_chromosomes()

        # Lookup tables
        with open(
            LOOKUP_DIR / "chr_to_prom.json",
            encoding="utf-8"
        ) as f:
            self.PROM_TO_CHROM = json.load(f)

        with open(
            LOOKUP_DIR / "promoter_lookup_10kbp.json",
            encoding="utf-8"
        ) as f:
            self.PROM_LOOKUP = json.load(f)

        with open(
            LOOKUP_DIR / "AtlasID_to_chromAPI.json",
            encoding="utf-8"
        ) as f:
            self.SAMPLE_TO_ID = json.load(f)

        self.ID_TO_SAMPLE = {
            v: k for k, v in self.SAMPLE_TO_ID.items()
        }

        self.M_main = self._derive_chromapi_ids(self.M_main)
        
        with open(
                LOOKUP_DIR / "l1CHARITEintact_lookup_10kbp.json",
                encoding="utf-8"        
        ) as f:
                self.L1INTACT_LOOKUP = json.load(f)
                
        # Frontend autocomplete
        self.PROMOTER_GENES = sorted(
            self.PROM_LOOKUP.keys()
        )

        self._check_id_map_consistency()

    def _derive_chromapi_ids(self, master: pl.DataFrame) -> pl.DataFrame:
        """Take ChromAPI_ID from the id map, overwriting whatever the master shipped.

        The master carries a ChromAPI_ID column of its own, and in release 2 it was stale:
        a sequential 0..1041 numbering, while the shards are addressed by the id map's
        lineage-ordered 0..4400. They disagreed for all 1040 samples.

        Every service that names a sample joins metadata onto contacts on this column
        (services/region.py:get_meta_small, and the meta_lf frames in promoters.py,
        pixel_interactions.py and chromosome_export.py). With two numberings that overlap
        in range but mean different things, that join does not fail — it matches the
        wrong row. Measured before this fix: asking for SCA00002, SCA00003, SCA00006 and
        SCA00007 returned contacts labelled SCA00001, SCA00002, SCA00415 and SCA01022,
        and 772 of the 1040 samples had a real id inside the stale column's range, so
        three quarters of the atlas could come back under another sample's name.

        Deriving it here rather than repairing the CSV is the same argument as the HiGlass
        uids: a column that is a copy of the id map is a column that can drift from it,
        and nothing downstream would notice. Now there is one source, and the CSV's own
        value is inert.

        _check_id_map_consistency() reports the disagreement so a stale master is visible
        rather than silently corrected.
        """
        if not self.SAMPLE_TO_ID or master is None:
            return master

        derived = pl.Series(
            "ChromAPI_ID",
            [self.SAMPLE_TO_ID.get(a) for a in master["AtlasID"].to_list()],
            dtype=pl.Int64,
        )
        if "ChromAPI_ID" in master.columns:
            self._stale_chromapi_ids = int(
                (master["ChromAPI_ID"].cast(pl.Int64) != derived).sum()
            )
        return master.with_columns(derived)

    def _check_bin_table_chromosomes(self):
        """Refuse to boot if a bin table's chromosome set is not QUERY_CHROMOSOMES.

        validate_query_chrom() turns the constant into a 400 on every request, so the
        constant had better describe the tables. A table with chrY in it would mean
        the exclusion was never applied to that release; one missing chrX would mean
        the API advertises a chromosome it cannot serve. Either way, wrong from the
        first request — better to say so before the first request.
        """
        expected = set(QUERY_CHROMOSOMES)
        for res, table in self.BIN_TABLES.items():
            got = set(table["chrom"].unique().to_list())
            if got != expected:
                raise RuntimeError(
                    f"bin table {res}: chromosome set does not match QUERY_CHROMOSOMES "
                    f"(extra: {sorted(got - expected)}, missing: {sorted(expected - got)})"
                )

    def _check_id_map_consistency(self):
        """Refuse to serve a master / id-map / PQ_DB combination that disagrees.

        ChromAPI_ID is not a label, it is the addressing scheme: grouped_parquet_path()
        picks the shard by `ChromAPI_ID // group_size` and services/region.py then filters
        *inside* that shard on the same value. A release swap therefore has to move three
        things together — PQ_DB, META_MASTER and lookup_tables/AtlasID_to_chromAPI.json
        (see the note at config.py:26) — and release 2 reassigns 766 of the 773 samples it
        shares with release 1.

        Getting that wrong does not raise. A valid shard opens, rows carrying that ID are
        found, metadata joins onto it, and one sample's contacts come back under another
        sample's name. Nothing downstream can detect it, which is why the check belongs at
        startup: a boot that fails loudly is the only cheap signal available.

        Not a lineage check. Lineage never reaches a path — it is read once, by
        filter_group_samples(), to choose *which* samples to fetch. Re-curating a sample's
        lineage moves it between result sets, never between files, so it cannot invalidate
        this or the database.
        """
        # Deferred: services.common imports `state`, so importing it at module scope would
        # be circular. Worth the awkwardness — reimplementing the path formula here would
        # mean the check agreed with a copy of the addressing logic rather than with the
        # addressing logic.
        from config import PARQUET_GROUP_SIZE, POLARS_S3_OPTIONS, PQ_DB, USE_S3
        from services.common import grouped_parquet_path, join_uri

        problems: list[str] = []

        stale = getattr(self, "_stale_chromapi_ids", 0)
        if stale:
            # Not fatal: _derive_chromapi_ids() has already replaced the column, so the
            # joins are correct. Logged loudly because a master this far out of step is a
            # sign the CSV was regenerated without its ids, and the next thing to read it
            # directly — a script, a notebook — will not have this correction.
            logger.warning(
                "%d of %d master rows carried a ChromAPI_ID that disagrees with %s. "
                "The id map wins; the master's column is ignored. Regenerate the master "
                "from the map, or drop the column.",
                stale, self.M_main.height, LOOKUP_DIR / "AtlasID_to_chromAPI.json",
            )

        master_ids = set(self.M_main["AtlasID"].to_list())
        unmapped = sorted(master_ids - set(self.SAMPLE_TO_ID))
        if unmapped:
            problems.append(
                "%d master AtlasIDs have no ChromAPI_ID: %s%s"
                % (len(unmapped), ", ".join(unmapped[:10]),
                   " ..." if len(unmapped) > 10 else "")
            )

        # ID_TO_SAMPLE is built by inverting SAMPLE_TO_ID, so a collision does not raise —
        # it silently drops one sample and hands its ID to another.
        if len(self.ID_TO_SAMPLE) != len(self.SAMPLE_TO_ID):
            seen: dict[int, str] = {}
            clashes = []
            for atlas_id, cid in self.SAMPLE_TO_ID.items():
                if cid in seen:
                    clashes.append("%d -> %s / %s" % (cid, seen[cid], atlas_id))
                else:
                    seen[cid] = atlas_id
            problems.append(
                "%d ChromAPI_IDs are assigned to more than one sample: %s"
                % (len(clashes), "; ".join(clashes[:10]))
            )

        problems.extend(self._probe_id_shard(
            PQ_DB, USE_S3, POLARS_S3_OPTIONS, PARQUET_GROUP_SIZE,
            grouped_parquet_path, join_uri,
        ))

        if problems:
            raise RuntimeError(
                "Metadata and contact database disagree — refusing to start, because "
                "serving on would return one sample's contacts under another's name.\n"
                "  PQ_DB       = %s\n  META_MASTER = %s\n  id map      = %s\n\n  %s\n\n"
                "PQ_DB, the master and the id map belong to one release and must be "
                "swapped together."
                % (PQ_DB, META_MASTER, LOOKUP_DIR / "AtlasID_to_chromAPI.json",
                   "\n  ".join(problems))
            )

    def _probe_id_shard(
        self, pq_db, use_s3, s3_options, group_sizes, grouped_parquet_path, join_uri,
    ) -> list[str]:
        """Compare the IDs a shard really holds against the ones the map assigns to it.

        Two shards, chosen to fail for different reasons: the one holding the *highest*
        assigned ID catches a release-span mismatch outright (release 2 runs to 4400,
        release 1 stops at 793, so the file is usually absent), and the *densest* one
        catches a same-span reshuffle, where both maps address a file that exists and
        only its contents give the swap away.

        Returns descriptions of what disagreed; [] if it agrees or could not be read.
        A shard that cannot be read is a warning, not a failure: CI runs dataless and
        the fixture trees in tests/ have no contact database at all. Absence says nothing
        about correctness — only a shard that was read and disagreed does.
        """
        if not self.SAMPLE_TO_ID:
            return []
        group_size = group_sizes[ID_PROBE_RESOLUTION]

        by_group: dict[int, set[int]] = {}
        for cid in self.SAMPLE_TO_ID.values():
            by_group.setdefault(int(cid) // group_size, set()).add(int(cid))

        highest = max(self.SAMPLE_TO_ID.values()) // group_size
        densest = max(by_group, key=lambda g: len(by_group[g]))

        base = join_uri(pq_db, ID_PROBE_RESOLUTION)
        problems = []
        for group_num in dict.fromkeys((highest, densest)):
            expected = by_group[group_num]
            path = grouped_parquet_path(
                base, ID_PROBE_CHROM, min(expected), group_size,
            )
            scan_args = {"storage_options": s3_options} if use_s3 and s3_options else {}
            try:
                found = set(
                    pl.scan_parquet(path, **scan_args)
                    .select(pl.col("ChromAPI_ID").unique())
                    .collect()["ChromAPI_ID"]
                    .to_list()
                )
            except Exception as exc:
                logger.warning(
                    "Could not probe %s — skipping the id-map/database check for it. "
                    "Startup continues; the map and the database have NOT been verified "
                    "to match. (%s: %s)",
                    path, type(exc).__name__, exc,
                )
                continue

            only_db = sorted(found - expected)
            only_map = sorted(expected - found)
            if only_db or only_map:
                problems.append(
                    "%s holds %d ChromAPI_IDs, the map assigns it %d: "
                    "%d only in the database (%s), %d only in the map (%s)"
                    % (path, len(found), len(expected),
                       len(only_db), ", ".join(str(i) for i in only_db[:5]) or "-",
                       len(only_map), ", ".join(str(i) for i in only_map[:5]) or "-")
                )
        return problems


state = AppState()


def get_app_state() -> AppState:
    return state
