#!/usr/bin/env bash
# Point hv_metadata at a release, or back.
#
# ChromAPI_ID addresses the parquet shards, so the master, the id map and PQ_DB have to
# describe the same release. Getting it half-right does not fail: a valid shard opens,
# rows with that ID are found, metadata joins on, and one sample's contacts come back
# under another sample's name. chromapi's startup check (state._check_id_map_consistency)
# refuses to boot on that, which is what makes this script safe to get wrong — but it
# only covers the two files below, NOT the env. PQ_DB and SUB_PQ move with them, by hand.
#
# The links are relative on purpose: docker-compose mounts ./data at /data, so an
# absolute host path resolves on the host and dangles inside the container.
#
#   scripts/utils/release_cutover.sh r2 --dry-run
#   scripts/utils/release_cutover.sh r2
#   scripts/utils/release_cutover.sh r1          # straight back
set -euo pipefail

RELEASE="${1:-}"
DRY=""
[[ "${2:-}" == "--dry-run" ]] && DRY=1
DATA_ROOT="${DATA_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)/data}"
META="$DATA_ROOT/hv_metadata"

case "$RELEASE" in
  r1)
    MASTER="../release1/metadata/MasterTable_full_metadata.csv"
    UUIDS="../release1/metadata/MasterTable_HiGlassUUIDs.tsv"
    IDMAP="../../release1/metadata/lookup_tables/AtlasID_to_chromAPI.json"
    FILEATT="../release1/metadata/master_file_attr/master_mcool_fileInfo_20260127.tsv"
    ;;
  r2)
    MASTER="../release2/metadata/master/MasterTable_full_metadata.csv"
    UUIDS="../release2/metadata/MasterTable_HiGlassUUIDs.tsv"
    IDMAP="../../release2/metadata/lookup_tables/AtlasID_to_chromAPI.json"
    FILEATT="../release2/metadata/master/file_info/MasterTable_mcool_fileAttr.tsv"
    ;;
  *)
    echo "usage: $0 {r1|r2} [--dry-run]" >&2; exit 2 ;;
esac

# Resolve and check every target BEFORE moving any link. A half-applied cutover is the
# one state the startup check cannot help with, because it looks like a real mismatch.
check() {  # $1 link path, $2 relative target
    local dir target
    dir="$(dirname "$1")"
    target="$dir/$2"
    if [[ ! -e "$target" ]]; then
        echo "MISSING: $2" >&2
        echo "         (resolved to $target)" >&2
        return 1
    fi
}

echo "hv_metadata: $META"
echo "release:     $RELEASE"
echo
missing=0
# Four links, not three. The mcool file-attribute table lives in META_DIR and
# state.load() joins it onto the master, so leaving it behind gives release 1's master
# release 2's resolutions and normalisations — 437 of the 773 shared samples differ.
for pair in "MasterTable_full_metadata.csv|$MASTER" \
            "MasterTable_HiGlassUUIDs.tsv|$UUIDS" \
            "lookup_tables/AtlasID_to_chromAPI.json|$IDMAP" \
            "MasterTable_mcool_fileAttr.tsv|$FILEATT"; do
    link="${pair%%|*}"; target="${pair##*|}"
    printf "  %-42s\n      now: %s\n      new: %s\n" \
        "$link" "$(readlink "$META/$link" 2>/dev/null || echo '(real file)')" "$target"
    check "$META/$link" "$target" || missing=1
done
(( missing )) && { echo; echo "refusing to switch — fix the missing targets first" >&2; exit 1; }

if [[ -n "$DRY" ]]; then
    echo
    echo "(dry run — nothing changed)"
    exit 0
fi

ln -sfn "$MASTER" "$META/MasterTable_full_metadata.csv"
ln -sfn "$UUIDS"  "$META/MasterTable_HiGlassUUIDs.tsv"
ln -sfn "$IDMAP"  "$META/lookup_tables/AtlasID_to_chromAPI.json"
ln -sfn "$FILEATT" "$META/MasterTable_mcool_fileAttr.tsv"

echo
echo "switched to $RELEASE."
echo "Now move the env to match, or chromapi will refuse to start:"
if [[ "$RELEASE" == "r2" ]]; then
    echo "  PQ_DB and SUB_PQ: unset (config.py defaults to hot/db_parquet_v2 and releases/r2.0/compartments/calder/parquet_db)"
    echo "  or explicitly PQ_DB=s3://\${S3HV_BUCKET}/hot/db_parquet_v2, SUB_PQ=s3://\${S3HV_BUCKET}/releases/r2.0/compartments/calder/parquet_db"
else
    echo "  PQ_DB=s3://\${S3HV_BUCKET}/hot/db_parquet"
    echo "  SUB_PQ=/data/release1/db_pq_local/pq_subcomp"
fi
