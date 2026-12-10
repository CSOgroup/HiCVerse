#!/usr/bin/env bash
# hg_tracks_sync.sh -- pull the HiGlass track files from the HiCVerse S3 bucket to the VM's disk.
#
# S3 is the single source; the VM only reads it, with the READ-ONLY key (hicverse-r). Tracks are
# copied, not streamed, because a beddb is an SQLite database (needs a real local file).
# The .mcool maps are NOT synced: hgapi reads them from S3 directly (tilesets/s3_cooler.py).
#
#   S3: samples/compartments/calder/subcomp/domains_beddb/   ->  $HG_MEDIA_DIR/beddb/
#
# hgapi's registry names these files beddb/<AtlasID>_calder.beddb under /data/media, so the
# synced folder is bind-mounted at /data/media/beddb (HG_BEDDB_HOST_DIR in docker-compose.yml).
#
# Usage:   hg_tracks_sync.sh [--dry-run]
# Config:  /etc/hicverse/s3-ro.env (or $HG_SYNC_ENV), mode 600, with
#            AWS_ACCESS_KEY_ID=...        # hicverse-r, read-only
#            AWS_SECRET_ACCESS_KEY=...
#            S3_ENDPOINT=...              # the S3 endpoint URL
#            S3_BUCKET=...                # the HiCVerse bucket
#          optional: HG_MEDIA_DIR
# Needs:   rclone (sudo dnf install -y rclone, from EPEL; or the static binary from rclone.org)
#
# Safe to run repeatedly (systemd timer): copies only changed files, holds a lock so two runs
# never overlap, refuses to run against an empty source, and deletes at most MAX_DELETE local
# files per run (a half-published prefix must not wipe the served tracks).
set -euo pipefail

ENV_FILE=${HG_SYNC_ENV:-/etc/hicverse/s3-ro.env}
[[ -r "$ENV_FILE" ]] || { echo "error: cannot read $ENV_FILE (read-only S3 key)" >&2; exit 1; }
set -a; . "$ENV_FILE"; set +a

S3_ENDPOINT=${S3_ENDPOINT:-${S3HV_ENDPOINT:-}}
S3_BUCKET=${S3_BUCKET:-${S3HV_BUCKET:-}}
[[ -n "$S3_ENDPOINT" && -n "$S3_BUCKET" ]] || { echo "error: set S3_ENDPOINT and S3_BUCKET in $ENV_FILE" >&2; exit 1; }
HG_MEDIA_DIR=${HG_MEDIA_DIR:-/srv/hvdata/hg_media}
MAX_DELETE=${MAX_DELETE:-50}
DRY=()
[[ "${1:-}" == "--dry-run" ]] && DRY=(--dry-run)

command -v rclone >/dev/null || { echo "error: rclone not found (sudo dnf install -y rclone)" >&2; exit 1; }
[[ -n "${AWS_ACCESS_KEY_ID:-}" && -n "${AWS_SECRET_ACCESS_KEY:-}" ]] || { echo "error: AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY not set in $ENV_FILE" >&2; exit 1; }

export RCLONE_S3_PROVIDER=Other RCLONE_S3_ENV_AUTH=true RCLONE_S3_ENDPOINT="$S3_ENDPOINT"

# S3 prefix (under the bucket root)                          local folder (under HG_MEDIA_DIR)
PAIRS=(
  "samples/compartments/calder/subcomp/domains_beddb        beddb"
)

mkdir -p "$HG_MEDIA_DIR"
exec 9>"$HG_MEDIA_DIR/.hg_tracks_sync.lock"
flock -n 9 || { echo "another sync is running; exiting"; exit 0; }

for pair in "${PAIRS[@]}"; do
  read -r src dst <<<"$pair"
  remote=":s3:$S3_BUCKET/$src"
  n=$(rclone lsf "$remote" --files-only --exclude .keep --s3-no-check-bucket 2>/dev/null | wc -l)
  if [[ "$n" -eq 0 ]]; then
    echo "skip $src: no objects on S3 (refusing to sync an empty source)" >&2
    continue
  fi
  mkdir -p "$HG_MEDIA_DIR/$dst"
  echo "$(date '+%F %T') sync $src ($n objects) -> $HG_MEDIA_DIR/$dst ${DRY[*]}"
  # rclone writes each file to a temp name and renames it into place, so hgapi workers that
  # already hold an open beddb keep reading the old one until they reopen it.
  set +e
  rclone sync "$remote" "$HG_MEDIA_DIR/$dst" "${DRY[@]}" \
    --exclude .keep --s3-no-check-bucket --transfers 8 --checkers 16 \
    --max-delete "$MAX_DELETE" --stats-one-line --stats 0 -v 2>&1 \
    | grep -vE "NOTICE: Config file"
  rc=${PIPESTATUS[0]}
  set -e
  [[ $rc -eq 0 ]] || { echo "error: rclone sync of $src failed (exit $rc)" >&2; exit "$rc"; }
  echo "$(date '+%F %T') $dst: $(find "$HG_MEDIA_DIR/$dst" -type f | wc -l) local files"
done
