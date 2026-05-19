#!/bin/bash
set -euo pipefail

SRC="/mnt/ndata/karol/atlas_hic_public/main_collection/mcool/ENCODE"
DEST="/mnt/ndata/karol/projects/atlas/data/remote_only/backups"
DATE=$(date +%Y%m%d)
ARCHIVE="$DEST/ENCODE_mcool_backup_$DATE.tar.zst"

mkdir -p "$DEST"

tar -C "$(dirname "$SRC")" \
    -cf - "$(basename "$SRC")" | \
    zstd -T0 -15 --long=31 -o "$ARCHIVE"
