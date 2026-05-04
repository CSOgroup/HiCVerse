#!/usr/bin/env bash
set -euo pipefail

META="/mnt/ndata/karol/atlas_hic_public/metadata/metadata_freeze_2026-01-19.csv"
docker_access_point="/mnt/ndata/karol/hicVerse/higlass-tmp-backup"
container_name="higlass-hicverse_dev"

declare -A cool_master_runs=(
    [hicVerse_NCBI]="/mnt/ndata/karol/atlas_hic_public/main_collection/mcool/NCBI"
    [hicVerse_ENCODE]="/mnt/ndata/karol/atlas_hic_public/main_collection/mcool/ENCODE"
    [hicVerse_4DN]="/mnt/ndata/karol/atlas_hic_public/main_collection/mcool/4DN"
)

x=0
check_requirements() {
  [[ -f "$META" ]] || { echo "Metadata file not found: $META" >&2; exit 1; }
  [[ -d "$docker_access_point" ]] || { echo "Docker access dir not found: $docker_access_point" >&2; exit 1; }

  docker inspect "$container_name" >/dev/null 2>&1 || {
    echo "Container not found: $container_name" >&2
    exit 1
  }
}

check_map() {
  local file_name="$1"
  docker exec "$container_name" test -f "/tmp/${file_name}.mcool" || {
    echo "File /tmp/${file_name}.mcool does not exist in container" >&2
    exit 1
  }
}

get_atlas_id() {
  local name="$1"

  # Assumes atlas filename is in column 2 and atlas_id in column 1.
  # Adjust if your CSV layout differs.
  awk -F',' -v target="$name" '
    NR > 1 && $2 == target { print $1; exit }
  ' "$META"
}

hicverse_docker_ingest() {
  local f_name="$1"
  local project_name="$2"

  docker exec "$container_name" python higlass-server/manage.py ingest_tileset \
    --filename "/tmp/${f_name}.mcool" \
    --filetype cooler \
    --datatype matrix \
    --name "${f_name}" \
    --project-name "${project_name}" 
}

check_requirements

for key in "${!cool_master_runs[@]}"; do
  project_name="$key"
  master_path="${cool_master_runs[$key]}"

  echo "Processing project: $project_name"

  shopt -s nullglob
  files=("$master_path"/*.mcool)
  shopt -u nullglob

  if [[ ${#files[@]} -eq 0 ]]; then
    echo "No .mcool files found in: $master_path"
    continue
  fi

  for f in "${files[@]}"; do
    ((x+=1))
    name=$(basename "$f" .mcool)
    mcool_file_path="$docker_access_point/${name}.mcool"

    echo "[$x] Copying $f"
    cp "$f" "$mcool_file_path"

    cleanup() {
      rm -f "$mcool_file_path"
    }
    trap cleanup RETURN
    ## what is trap?
    check_map "$name"

    atlas_id=$(get_atlas_id "$name" || true)
    if [[ -z "${atlas_id:-}" ]]; then
      echo "Warning: no atlas_id found for $name in metadata"
    else
      echo "Found atlas_id=$atlas_id for $name"
    fi

    echo "Ingesting $name.mcool into project $project_name"
    hicverse_docker_ingest "$name" "$project_name"

    echo "Ingestion completed for $name.mcool"
    rm -f "$mcool_file_path"
    trap - RETURN
  done
done
