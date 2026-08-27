#!/usr/bin/env bash
# Build a metadata table (resolutions, normalizations, chromosomes, chrom sizes) for .hic or .mcool files.
# Author: Karol Piera

set -euo pipefail

CHROM_RES=50000
JOBS=$(nproc)

usage() {
    cat <<EOF
Usage: $(basename "$0") -i <input_dir> -o <output_tsv> -f <hic|mcool> [-r <res>] [-j <jobs>]

  -i  Directory containing .hic or .mcool files
  -o  Output TSV file
  -f  File type: hic or mcool
  -r  Resolution (bp) used to query chroms and normalizations [${CHROM_RES}]
  -j  Parallel jobs [${JOBS}]
  -h  This help

Output columns (tab-separated):
  AtlasID | AvailableResolutions | Normalizations | Chromosomes | ChromSizes | NormQueryResolution

  Chromosomes — comma-separated chrom labels (e.g. chr1,chr2,...)
  ChromSizes  — comma-separated label:size pairs (e.g. chr1:248956422,chr2:242193529,...)
  NormQueryResolution — the resolution actually used to query chroms/normalizations.
                  For .hic, normalizations are resolution-dependent, so this makes the
                  table self-describing instead of encoding it in a header label.
EOF
    exit 1
}

while getopts ":i:o:f:r:j:h" opt; do
    case $opt in
        i) INPUT_DIR=$OPTARG ;;
        o) OUTPUT_TSV=$OPTARG ;;
        f) FILE_TYPE=$OPTARG ;;
        r) CHROM_RES=$OPTARG ;;
        j) JOBS=$OPTARG ;;
        h) usage ;;
        *) echo "Unknown option: -$OPTARG" >&2; usage ;;
    esac
done

[[ -z "${INPUT_DIR:-}"  ]] && { echo "Error: -i required" >&2; usage; }
[[ -z "${OUTPUT_TSV:-}" ]] && { echo "Error: -o required" >&2; usage; }
[[ -z "${FILE_TYPE:-}"  ]] && { echo "Error: -f required" >&2; usage; }
[[ "$FILE_TYPE" != "hic" && "$FILE_TYPE" != "mcool" ]] && {
    echo "Error: -f must be 'hic' or 'mcool'" >&2; usage; }

command -v hictk    &>/dev/null || { echo "Error: hictk not found" >&2; exit 1; }
command -v parallel &>/dev/null || { echo "Error: GNU parallel not found" >&2; exit 1; }

fmt_resolution() {
    awk '{
        bp = $1
        if (bp >= 1000000) {
            v = bp / 1000000
            printf (v == int(v)) ? "%dMbp\n" : "%.4gMbp\n", v
        } else {
            v = bp / 1000
            printf (v == int(v)) ? "%dkbp\n" : "%.4gkbp\n", v
        }
    }'
}
export -f fmt_resolution

process_file() {
    local f=$1
    local file_type=$2
    local chrom_res=$3

    local sample_id query_res resolutions norms chroms chromsizes

    sample_id=$(basename "$f" ".${file_type}")

    # Resolutions
    resolutions=$(hictk dump -t resolutions "$f" \
        | fmt_resolution \
        | paste -sd,)

    # Pick query resolution: use chrom_res if present, else coarsest available
    if hictk dump -t resolutions "$f" | grep -qx "${chrom_res}"; then
        query_res=$chrom_res
    else
        query_res=$(hictk dump -t resolutions "$f" | tail -n 1)
        echo "  [WARN] ${sample_id}: ${chrom_res}bp not found, using ${query_res}bp for chroms/norms" >&2
    fi

    # All chromosomes (unfiltered — use to identify what needs sanitizing)
    chroms=$(hictk dump -t chroms --resolution "$query_res" "$f" \
        | sort -V \
        | awk '{print $1}' \
        | paste -sd,)

    # Chromosome sizes, paired with their label (name:size,name:size,...)
    chromsizes=$(hictk dump -t chroms --resolution "$query_res" "$f" \
        | sort -V \
        | awk 'BEGIN{OFS=":"} {print $1,$2}' \
        | paste -sd,)

    # Normalizations
    norms=$(hictk dump -t normalizations --resolution "$query_res" "$f" \
        | paste -sd,)
    [[ -z "$norms" ]] && norms="NONE"

    printf '%s\t%s\t%s\t%s\t%s\t%s\n' \
        "$sample_id" "$resolutions" "$norms" "$chroms" "$chromsizes" "$query_res"
}
export -f process_file

# ── Main ───────────────────────────────────────────────────────────────────────
mapfile -t files < <(find "$INPUT_DIR" -maxdepth 1 -name "*.${FILE_TYPE}" | sort)

echo "Found ${#files[@]} .${FILE_TYPE} files in ${INPUT_DIR}"
echo "Using ${CHROM_RES}bp for chroms/norms | ${JOBS} parallel jobs"

printf 'AtlasID\tAvailableResolutions\tNormalizations\tChromosomes\tChromSizes\tNormQueryResolution\n' > "$OUTPUT_TSV"
parallel -j "$JOBS" --bar \
    process_file {} "$FILE_TYPE" "$CHROM_RES" \
    ::: "${files[@]}" \
    | sort -k1,1 >> "$OUTPUT_TSV"

echo "Done. $(( $(wc -l < "$OUTPUT_TSV") - 1 )) entries → ${OUTPUT_TSV}"
