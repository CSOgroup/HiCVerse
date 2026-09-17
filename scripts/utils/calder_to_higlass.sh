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
# CALDER's original rank colour, converted to the "R,G,B" form bed9 requires
# (release-1 CALDER emits 255,72,72 while release-2 emits #FF4848 — same palette,
# different encoding, and bedToBigBed only accepts the former).
#
# Running this over already-sliced files is a no-op for the label, so an input
# directory may hold raw or previously processed BEDs.
#
# Author: Karol Piera

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CHROMSIZES="${SCRIPT_DIR}/assets/hg38.chrom.sizes"
JOBS=$(nproc)

usage() {
    cat <<EOF
Usage: $(basename "$0") -i <input_dir> -o <output_dir> [-c <chrom.sizes>] [-j <jobs>]

  -i  Directory of CALDER .bed files (searched at maxdepth 1)
  -o  Output directory (created if absent)
  -c  chrom.sizes file [${CHROMSIZES}]
  -j  Parallel jobs [${JOBS}]
  -h  This help

Outputs, per input <sample>.bed:

  <output_dir>/subcomp_8RGB/<sample>.bed            sliced to the 8 subcompartments,
                                                    score 0, R,G,B colour, sorted (bed9)
  <output_dir>/subcomp_BigBed/<sample>.bb           bigBed
  <output_dir>/subcomp_beddb/<sample>_calder.beddb  clodius aggregation for HiGlass
  <output_dir>/logs/<sample>.log                    per-sample tool output + warnings

Handles both CALDER colour encodings in column 9: "255,72,72" (release 1) and
"#FF4848" (release 2). Hex is converted — bed9 accepts only the decimal triplet.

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

BED_DIR="${OUTPUT_DIR}/subcomp_8RGB"
BB_DIR="${OUTPUT_DIR}/subcomp_BigBed"
BEDDB_DIR="${OUTPUT_DIR}/subcomp_beddb"
LOG_DIR="${OUTPUT_DIR}/logs"
mkdir -p "$BED_DIR" "$BB_DIR" "$BEDDB_DIR" "$LOG_DIR"

process_one() {
    set -euo pipefail
    local f=$1
    # strip .bed.gz or .bed, so both spellings yield the same sample name
    local n; n=$(basename "$f"); n=${n%.gz}; n=${n%.bed}

    # gzipped input is decompressed to a scratch file rather than piped: the awk
    # below takes chrom.sizes as its first input and the bed as its second, so it
    # needs a real second path. Removed on any exit from this function.
    local tmp_bed=""
    if [[ "$f" == *.gz ]]; then
        tmp_bed=$(mktemp "${TMPDIR:-/tmp}/calder_${n}_XXXXXX.bed")
        # shellcheck disable=SC2064
        trap "rm -f '$tmp_bed'" RETURN
        if ! gzip -cd "$f" > "$tmp_bed"; then
            echo "  [FAIL] ${n}: could not decompress" >&2
            return 1
        fi
        f="$tmp_bed"
    fi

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
        function hex2dec(h,   i, c, v, n) {
            n = 0; h = toupper(h)
            for (i = 1; i <= length(h); i++) {
                c = substr(h, i, 1)
                v = index("0123456789ABCDEF", c) - 1
                if (v < 0) return -1
                n = n * 16 + v
            }
            return n
        }
        NR == FNR { sz[$1] = $2; next }
        /^(#|track|browser)/ { next }
        NF < 9 { bad++; next }
        !($1 in sz) { skipped++; next }
        $2 >= sz[$1] { past++; next }
        {
            # CALDER rounds the last bin of a chromosome up to the bin edge, so the
            # final interval can end past the chromosome (chr7 +4 kb, chr11 +13 kb).
            # bedToBigBed rejects the whole file for it; clamp to the real end.
            if ($3 > sz[$1]) { $3 = sz[$1]; clamped++ }
            if ($8 > sz[$1]) { $8 = sz[$1] }

            # Truncate only if deeper than 3, so already-sliced input is unchanged
            # (a blind 3-token join would turn a 2-token label into "A.1.").
            if (split($4, a, ".") > 3) $4 = a[1] "." a[2] "." a[3]
            $5 = 0

            # bed9 itemRgb must be "R,G,B" or "0"; release-2 CALDER writes "#RRGGBB".
            if ($9 ~ /^#[0-9A-Fa-f][0-9A-Fa-f][0-9A-Fa-f][0-9A-Fa-f][0-9A-Fa-f][0-9A-Fa-f]$/) {
                $9 = hex2dec(substr($9, 2, 2)) "," hex2dec(substr($9, 4, 2)) "," hex2dec(substr($9, 6, 2))
                hex++
            } else if ($9 != "0" && $9 !~ /^[0-9]+,[0-9]+,[0-9]+$/) {
                badrgb++
                next
            }

            print $1, $2, $3, $4, $5, $6, $7, $8, $9
        }
        END {
            if (bad)     print "[WARN] " bad " malformed line(s) dropped (<9 columns)" > "/dev/stderr"
            if (skipped) print "[WARN] " skipped " line(s) dropped: chrom absent from chrom.sizes" > "/dev/stderr"
            if (past)    print "[WARN] " past " line(s) dropped: start beyond chromosome end" > "/dev/stderr"
            if (badrgb)  print "[WARN] " badrgb " line(s) dropped: unparseable itemRgb in column 9" > "/dev/stderr"
            if (clamped) print "[INFO] " clamped " interval(s) clamped to the chromosome end" > "/dev/stderr"
            if (hex)     print "[INFO] " hex " hex colour(s) converted to R,G,B" > "/dev/stderr"
        }
    ' "$CHROMSIZES" "$f" 2>>"$log" | sort -k1,1 -k2,2n > "$ready_bed"

    if [[ ! -s "$ready_bed" ]]; then
        echo "[ERROR] no usable records after filtering" >>"$log"
        echo "  [FAIL] ${n}: no usable records (see ${log})" >&2
        return 1
    fi

    # Both tools create their output file before they can fail, leaving a truncated
    # artefact behind (a ~1.3 KB bigBed header). Delete it, so a failed sample never
    # leaves something a later ingest could mistake for a valid track.
    if ! bedToBigBed -type=bed9 "$ready_bed" "$CHROMSIZES" "$bb_file" >>"$log" 2>&1; then
        rm -f "$bb_file"
        echo "  [FAIL] ${n}: bedToBigBed failed (see ${log})" >&2
        return 1
    fi

    if ! clodius aggregate bedfile \
        --delimiter $'\t' \
        --chromsizes-filename "$CHROMSIZES" \
        --output-file "$beddb_file" \
        "$ready_bed" >>"$log" 2>&1; then
        rm -f "$beddb_file"
        echo "  [FAIL] ${n}: clodius failed (see ${log})" >&2
        return 1
    fi
}
export -f process_one
export BED_DIR BB_DIR BEDDB_DIR LOG_DIR CHROMSIZES
# GNU parallel runs jobs through $SHELL; exported functions need it to be bash.
export SHELL=/bin/bash

# ── Main ───────────────────────────────────────────────────────────────────────
# .bed.gz as well as .bed: release-2 CALDER output ships gzipped.
# One job per stem. An X.bed beside an X.bed.gz (a manual decompress left behind) used
# to schedule both, and they raced on the same X.bed / X.bb / X_calder.beddb. The bare
# .bed wins — it is what a decompress produces and needs no temp file.
mapfile -t files < <(
  find "$INPUT_DIR" -maxdepth 1 \( -name '*.bed' -o -name '*.bed.gz' \) \
    | awk '{ f=$0; sub(/\.gz$/, "", f); sub(/\.bed$/, "", f);
             if (!(f in seen) || $0 !~ /\.gz$/) { seen[f]=$0 } }
           END { for (f in seen) print seen[f] }' \
    | sort
)
(( ${#files[@]} )) || { echo "Error: no .bed or .bed.gz files found in $INPUT_DIR" >&2; exit 1; }

echo "Found ${#files[@]} .bed/.bed.gz file(s) in ${INPUT_DIR}"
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
