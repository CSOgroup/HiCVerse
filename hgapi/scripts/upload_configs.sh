#!/usr/bin/env bash
HIGLASS_URL="http://localhost:12100/api/v1/viewconfs/"
CONFIG_DIR="/mnt/ndata/karol/hicVerse/frontend/src/assets/higlass/sample_viewconfs"

OUTFILE="uploaded_viewconfs.tsv"

echo -e "AtlasID\tHiGlassUID" > "$OUTFILE"

for f in "$CONFIG_DIR"/*.json; do

    sample=$(basename "$f" .json)

    echo "Uploading $sample ..."

    uid=$(
        jq '{viewconf: .}' "$f" | \
        curl -s \
            -X POST \
            -H "Content-Type: application/json" \
            -d @- \
            "$HIGLASS_URL" | \
        jq -r '.uid // empty'
    )

    if [[ -n "$uid" ]]; then
        echo "  SUCCESS -> $uid"
        echo -e "${sample}\t${uid}" >> "$OUTFILE"
    else
        echo "  FAILED"
    fi

done

echo
echo "Saved mapping:"
echo "$OUTFILE"

