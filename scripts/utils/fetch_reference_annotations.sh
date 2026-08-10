#!/usr/bin/env bash
# Build the hg38 reference annotation assets served by chromAPI.
#
# The genome browser used to fetch genes and cytobands from api.genome.ucsc.edu on
# every view change. That is a third-party runtime dependency on the critical path
# of a page, it needs an external host in the CSP, and UCSC's REST API caps results
# at maxItemsOutput, which forced partial-coverage bookkeeping in the client.
#
# These assets are committed to the repo rather than built into data/. They are
# reference data: identical on every host and unchanged between releases. Keeping
# them in git means they travel with the code instead of becoming another
# per-host plane to provision (the failure mode that already bit updates.json and
# the Calder parquet).
#
# Re-run only to refresh the RefSeq annotation; the output is deterministic apart
# from UCSC's own updates.
#
# Author: Karol Piera

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT_DIR="$(cd "${SCRIPT_DIR}/../../chromapi" && pwd)/assets/hg38"
GENOME="hg38"
UCSC_BASE="https://hgdownload.soe.ucsc.edu/goldenPath/${GENOME}/database"

usage() {
    cat <<EOF
Usage: $(basename "$0") [-o <output_dir>]

  -o  Output directory [${OUT_DIR}]
  -h  This help

Writes:
  <out>/ncbiRefSeqCurated.tsv.gz   chrom, txStart, txEnd, name, name2, strand
  <out>/cytoBandIdeo.tsv.gz        chrom, chromStart, chromEnd, name, gieStain

Only the columns the browser renders are kept, so the shipped files are a
fraction of UCSC's genePred source.

Requires: curl, gzip, awk.
EOF
    exit 1
}

while getopts ":o:h" opt; do
    case $opt in
        o) OUT_DIR=$OPTARG ;;
        h) usage ;;
        *) echo "Unknown option: -$OPTARG" >&2; usage ;;
    esac
done

for tool in curl gzip awk; do
    command -v "$tool" &>/dev/null || { echo "Error: $tool not found" >&2; exit 1; }
done

mkdir -p "$OUT_DIR"

# Only the main assembly — the browser has no way to display alts/patches, and
# they would roughly double the row count.
is_primary='$1 ~ /^chr([0-9]+|X|Y|M)$/'

echo "Fetching ncbiRefSeqCurated…"
# genePred columns: bin name chrom strand txStart txEnd cdsStart cdsEnd
#                   exonCount exonStarts exonEnds score name2 ...
# Emit txStart/txEnd, not chromStart/chromEnd: the renderer reads
# `gene.txStart ?? gene.chromStart`, so txStart is its primary path and is also
# what UCSC's REST API returned for this track. Cytobands are the opposite —
# chromStart/chromEnd is primary there. Matching each track's own field names
# keeps this a drop-in replacement rather than something that works by fallback.
curl -fsSL "${UCSC_BASE}/ncbiRefSeqCurated.txt.gz" \
  | gzip -dc \
  | awk -v OFS='\t' '
      BEGIN { print "chrom", "txStart", "txEnd", "name", "name2", "strand" }
      $3 ~ /^chr([0-9]+|X|Y|M)$/ { print $3, $5, $6, $2, $13, $4 }
    ' \
  | gzip -9 > "${OUT_DIR}/ncbiRefSeqCurated.tsv.gz"

echo "Fetching cytoBandIdeo…"
curl -fsSL "${UCSC_BASE}/cytoBandIdeo.txt.gz" \
  | gzip -dc \
  | awk -v OFS='\t' '
      BEGIN { print "chrom", "chromStart", "chromEnd", "name", "gieStain" }
      $1 ~ /^chr([0-9]+|X|Y|M)$/ { print $1, $2, $3, $4, $5 }
    ' \
  | gzip -9 > "${OUT_DIR}/cytoBandIdeo.tsv.gz"

for f in ncbiRefSeqCurated cytoBandIdeo; do
    n=$(gzip -dc "${OUT_DIR}/${f}.tsv.gz" | tail -n +2 | wc -l)
    (( n > 0 )) || { echo "Error: ${f} came out empty" >&2; exit 1; }
    printf '  %-22s %7d rows  %s\n' "$f" "$n" "$(du -h "${OUT_DIR}/${f}.tsv.gz" | cut -f1)"
done

echo "Done -> ${OUT_DIR}"
