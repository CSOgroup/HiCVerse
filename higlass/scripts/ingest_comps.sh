#!/bin/bash
# Author: Karol Piera
# Title: Ingest subcompartments into HiGlass Docker container.
# Ingest subcompartments.

SUBCOMPS="/mnt/ndata/karol/atlas_hic_public/master_subcomps/domains_clodius_agg"
META="/mnt/ndata/karol/atlas_hic_public/metadata/metadata_freeze_2026-01-19.csv"

docker_access_point="/mnt/ndata/karol/hicVerse/higlass-tmp-backup"
PROJECT_NAME="HiCVerse_Subcompartments"

mkdir -p "$docker_access_point/subcomps"
#cp "$SUBCOMPS"/*.beddb "$docker_access_point/subcomps/"
container_name="higlass-hicverse_dev"

subcomp_access_point="$docker_access_point/subcomps"

for f in "$subcomp_access_point"/*.beddb; do
	name=$(basename "$f" .beddb)
	if [[ -f "$f" ]]; then
	    name=$(basename "$f" .beddb)
	    echo "Processing file: $name.beddb"
	    docker exec "$container_name" python higlass-server/manage.py ingest_tileset \
				--filename "/tmp/subcomps/${name}.beddb" \
				--filetype beddb \
				--datatype bedlike \
				--name "${name}" \
				--project-name "${PROJECT_NAME}" 
		else
		    echo "AtlasID not found for the file $name.bed.\n Skipping ingestion."
	fi
done
## any bugs above?
## - The script assumes that the .beddb files are directly in the specified directory. If there are subdirectories, it won't find them.
## - The script does not check if the files were ingested successfully. It might be useful
##   to add error handling to verify that the ingestion was successful for each file.
## - The script does not clean up the copied files in the Docker access point after ingestion. Depending on your storage needs, you might want to remove them after they have been ingested.
