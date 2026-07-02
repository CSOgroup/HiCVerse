#!/bin/bash
# Author: Karol Piera
# Title: Ingest subcompartments into HiGlass Docker container.
# Ingest subcompartments.

TADS="/mnt/ndata/karol/atlas_hic_public/master_TADS/TADs_consensus_clodius"
META="/mnt/ndata/karol/atlas_hic_public/metadata/metadata_freeze_2026-01-19.csv"

container_name="higlass-hicverse_dev"
docker_access_point="/mnt/ndata/karol/hicVerse/higlass-tmp-backup"

PROJECT_NAME="HiCVerse_ConsensusTADs"
mkdir -p "$docker_access_point/tads"

#cp "$TADS"/*.beddb "$docker_access_point/tads"
tad_access_point="$docker_access_point/tads"

for f in "$tad_access_point"/*.beddb; do
	if [[ -f "$f" ]]; then
	    name=$(basename "$f" .beddb)
	    echo "Processing file: $name.beddb"
	    docker exec "$container_name" python higlass-server/manage.py ingest_tileset \
				--filename "/tmp/tads/${name}.beddb" \
				--filetype beddb \
				--datatype bedlike \
				--name "${name}" \
				--project-name "${PROJECT_NAME}" 
		else
		    echo "AtlasID not found for the file $name.bed.\n Skipping ingestion."
	fi
done
## any bg?
## - The script assumes that the .beddb files are directly in the specified directory. If there are subdirectories, it won't find them.
## - The script does not check if the files were ingested successfully. It might be useful
##   to add error handling to verify that the ingestion was successful for each file.
