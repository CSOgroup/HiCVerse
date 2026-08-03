#!/usr/bin/env bash
# Convert raw CALDER subcompartment BED output into HiGlass-compatible tracks.
#
# CALDER writes a variable-depth tree label in column 4, e.g.
#
#   chr1  180000  190000  A.1.1.2.2.2.1.1.1.1  1  .  180000  190000  255,0,0
#
# Keeping the first three dot-separated tokens collapses that tree to one of the
# 8 subcompartments (A.1.1 A.1.2 A.2.1 A.2.2 B.1.1 B.1.2 B.2.1 B.2.2), which is
# what the browser tracks display. The score column is zeroed; column 9 keeps
# CALDER's original rank colour.
#
# Author: Karol Piera

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CHROMSIZES="${SCRIPT_DIR}/assets/hg38.chrom.sizes"
JOBS=$(nproc)

usage() {
    cat <<EOF
Usage: $(basename "$0") -i <input_dir> -o <output_dir> [-c <chrom.sizes>] [-j <jobs>]

  -i  Directory of raw CALDER .bed files (searched at maxdepth 1)
  -o  Output directory (created if absent)
  -c  chrom.sizes file [${CHROMSIZES}]
  -j  Parallel jobs [${JOBS}]
  -h  This help

Outputs, per input <sample>.bed:

  <output_dir>/bed/<sample>.bed             sliced to the 8 subcompartments,
                                            score 0, coordinate-sorted (bed9)
  <output_dir>/bb/<sample>.bb               bigBed
  <output_dir>/beddb/<sample>_calder.beddb  clodius aggregation for HiGlass
  <output_dir>/logs/<sample>.log            per-sample tool output + warnings

Requires: bedToBigBed (UCSC), clodius (pip install clodius), GNU parallel.
EOF
    exit 1
}

while getopts ":i:o:c:j:h" opt; do
    case $opt in
        i) INPUT_DIR=$OPTARG ;;
        o) OUTPUT_DIR=$OPTARG ;;
        c) CHROMSIZES=$OPTARG ;;
        j) JOBS=$OPTARG ;;
        h) usage ;;
        *) echo "Unknown option: -$OPTARG" >&2; usage ;;
    esac
done

[[ -z "${INPUT_DIR:-}"  ]] && { echo "Error: -i required" >&2; usage; }
[[ -z "${OUTPUT_DIR:-}" ]] && { echo "Error: -o required" >&2; usage; }
[[ -d "$INPUT_DIR"  ]] || { echo "Error: input directory not found: $INPUT_DIR" >&2; exit 1; }
[[ -r "$CHROMSIZES" ]] || { echo "Error: chrom.sizes not readable: $CHROMSIZES" >&2; exit 1; }

command -v bedToBigBed &>/dev/null || { echo "Error: bedToBigBed not found (UCSC userApps)" >&2; exit 1; }
command -v clodius     &>/dev/null || { echo "Error: clodius not found (pip install clodius)" >&2; exit 1; }
command -v parallel    &>/dev/null || { echo "Error: GNU parallel not found" >&2; exit 1; }
parallel --version 2>/dev/null | head -1 | grep -q '^GNU parallel' \
    || { echo "Error: 'parallel' is not GNU parallel (moreutils version is incompatible)" >&2; exit 1; }

BED_DIR="${OUTPUT_DIR}/bed"
BB_DIR="${OUTPUT_DIR}/bb"
BEDDB_DIR="${OUTPUT_DIR}/beddb"
LOG_DIR="${OUTPUT_DIR}/logs"
mkdir -p "$BED_DIR" "$BB_DIR" "$BEDDB_DIR" "$LOG_DIR"

process_one() {
    set -euo pipefail
    local f=$1
    local n; n=$(basename "$f" .bed)

    local ready_bed="${BED_DIR}/${n}.bed"
    local bb_file="${BB_DIR}/${n}.bb"
    local beddb_file="${BEDDB_DIR}/${n}_calder.beddb"
    local log="${LOG_DIR}/${n}.log"

    : > "$log"

    # Slice the CALDER tree label to the 8 subcompartments and zero the score.
    # Lines on chroms absent from chrom.sizes are dropped rather than passed on:
    # bedToBigBed aborts the whole file on an unknown chrom. The explicit
    # 9-column print guarantees bed9 even if the input carries extra columns.
    awk -v OFS='\t' '
        NR == FNR { ok[$1]; next }
        /^(#|track|browser)/ { next }
        NF < 9 { bad++; next }
        !($1 in ok) { skipped++; next }
        {
            split($4, a, ".")
            $4 = a[1] "." a[2] "." a[3]
            $5 = 0
            print $1, $2, $3, $4, $5, $6, $7, $8, $9
        }
        END {
            if (bad)     print "[WARN] " bad " malformed line(s) dropped (<9 columns)" > "/dev/stderr"
            if (skipped) print "[WARN] " skipped " line(s) dropped: chrom absent from chrom.sizes" > "/dev/stderr"
        }
    ' "$CHROMSIZES" "$f" 2>>"$log" | sort -k1,1 -k2,2n > "$ready_bed"

    if [[ ! -s "$ready_bed" ]]; then
        echo "[ERROR] no usable records after filtering" >>"$log"
        echo "  [FAIL] ${n}: no usable records (see ${log})" >&2
        return 1
    fi

    bedToBigBed -type=bed9 "$ready_bed" "$CHROMSIZES" "$bb_file" >>"$log" 2>&1

    clodius aggregate bedfile \
        --delimiter $'\t' \
        --chromsizes-filename "$CHROMSIZES" \
        --output-file "$beddb_file" \
        "$ready_bed" >>"$log" 2>&1
}
export -f process_one
export BED_DIR BB_DIR BEDDB_DIR LOG_DIR CHROMSIZES
# GNU parallel runs jobs through $SHELL; exported functions need it to be bash.
export SHELL=/bin/bash

# ── Main ───────────────────────────────────────────────────────────────────────
mapfile -t files < <(find "$INPUT_DIR" -maxdepth 1 -name '*.bed' | sort)
(( ${#files[@]} )) || { echo "Error: no .bed files found in $INPUT_DIR" >&2; exit 1; }

echo "Found ${#files[@]} .bed file(s) in ${INPUT_DIR}"
echo "chrom.sizes: ${CHROMSIZES} | ${JOBS} parallel jobs | output: ${OUTPUT_DIR}"

JOBLOG="${LOG_DIR}/joblog.tsv"
# --bar writes to /dev/tty, which does not exist under nohup / CI / a cron job.
BAR=()
[[ -t 2 ]] && BAR=(--bar)
parallel -j "$JOBS" ${BAR[@]+"${BAR[@]}"} --joblog "$JOBLOG" process_one {} ::: "${files[@]}" || true

failed=$(awk -F'\t' 'NR > 1 && $7 != 0 { sub(/^process_one /, "", $9); print $9 }' "$JOBLOG")
if [[ -n "$failed" ]]; then
    echo >&2
    echo "ERROR: $(wc -l <<<"$failed") of ${#files[@]} file(s) failed:" >&2
    sed 's|^|  |' <<<"$failed" >&2
    echo "See per-sample logs in ${LOG_DIR}/" >&2
    exit 1
fi

echo "Done. ${#files[@]} file(s) -> ${BED_DIR}, ${BB_DIR}, ${BEDDB_DIR}"
