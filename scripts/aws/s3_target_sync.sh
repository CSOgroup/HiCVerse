#!/usr/bin/env bash
# Author: Karol Piera
# Description: Sync a local directory to an S3 bucket prefix using AWS CLI.
# DEFINE: S3HV_ENDPOINT, S3HV_BUCKET, AWS_HV_PROFILE_RW, AWS_HV_PROFILE_R 

set -euo pipefail

usage() {
    echo "Usage: $0 -t <target_directory> -s <s3_remote_path>"
    echo
    echo "Remote path means path inside the bucket, e.g. hot/db_parquet/10kbp"
    echo
    echo "Example:"
    echo "  $0 -t /mnt/ndata/karol/atlas_hic_public/main_collection/mcool -s hot/db_parquet/10kbp"
}

S3_PREFIX=""
LOCAL_TARGET_DIR=""

while getopts ":t:s:h" opt; do
    case "${opt}" in
        t) LOCAL_TARGET_DIR="${OPTARG}" ;;
        s) S3_PREFIX="${OPTARG}" ;;
        h) usage; exit 0 ;;
        \?) echo "ERROR: Invalid option: -${OPTARG}" >&2; usage; exit 1 ;;
        :) echo "ERROR: Option -${OPTARG} requires an argument." >&2; usage; exit 1 ;;
    esac
done

if [[ -z "${LOCAL_TARGET_DIR}" ]]; then
    echo "ERROR: Target directory is required."
    usage
    exit 1
fi

if [[ -z "${S3_PREFIX}" ]]; then
    echo "ERROR: S3 prefix is required."
    usage
    exit 1
fi
    
# -----------------------------
# Configuration
# -----------------------------

S3_ENDPOINT="${S3HV_ENDPOINT:-http://scl-s3.unil.ch}"
AWS_PROFILE_RW="${AWS_HV_PROFILE_RW:-hicverse-rw}"
S3_BUCKET="${S3HV_BUCKET:-YOUR_BUCKET_NAME}"


# Normalize path
LOCAL_TARGET_DIR="$(realpath "$LOCAL_TARGET_DIR")"

# -----------------------------
# Display configuration
# -----------------------------

echo "==========================================="
echo "UNIL S3 Sync Configuration"
echo "==========================================="
echo "Local directory : $LOCAL_TARGET_DIR"
echo "Bucket          : $S3_BUCKET"
echo "S3 prefix       : $S3_PREFIX"
echo "Endpoint        : $S3_ENDPOINT"
echo "AWS profile     : $AWS_PROFILE_RW"
echo "==========================================="

# -----------------------------
# Run sync
# -----------------------------
aws s3 sync \
    "$LOCAL_TARGET_DIR/" \
    "s3://$S3_BUCKET/$S3_PREFIX/" \
    --profile "$AWS_PROFILE_RW" \
    --endpoint-url "$S3_ENDPOINT" \
    --only-show-errors \
    --no-progress

# -----------------------------
# Done
# -----------------------------

echo
echo "Sync completed successfully."
echo

echo "Remote contents:"
aws s3 ls \
    "s3://$S3_BUCKET/$S3_PREFIX/" \
    --profile "$AWS_HV_PROFILE_R" \
    --endpoint-url "$S3_ENDPOINT"
