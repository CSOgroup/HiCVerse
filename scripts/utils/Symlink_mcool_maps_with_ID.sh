#!/bin/bash
#set -euo pipefail
#set -x

# Info about atlas metadata:
# column 2 contains Atlas Unique ID.

# Organize atlas files into a structured symlinked directory.
# Assign map name to atlas ID based on metadata file.

# All maps in both cool and hic formats are organized into 4 categories:
# 1. ENCODE
# 2. 4DN
# 3. GEO_main (that basically means all NCBI/GEO datasets)
# 4. other (misc datasets that don't fit in above categories)

# The purpose of this script is to create a master directory.
# This master directory will contain symlinks to all maps in hic format.
# Each symlink will be named according to the Atlas Unique ID from metadata.
# This will facilitate easy access and organization of the maps.
# The verbose name of the map is not used in the symlink to keep it concise.

# Make output directories if they don't exist
symlink_path="/mnt/ndata/karol/atlas_hic_public/master_mcoolMaps"
meta='/mnt/ndata/karol/projects/atlas/metadata/master/MasterTable_curation.csv'

if [[ ! -d "$symlink_path" ]]; then mkdir -p "$symlink_path"; fi
# remove lod symlinks if they exist
find "$symlink_path" -type l -name "*.mcool" -exec rm {} \;

generate_symlink() {
    abs_path=$(realpath "$1" )
    out_path="$2"
    
    map_name=$(basename "$1" .mcool | cut -d'_' -f1-2)
    id=$(awk -F',' -v key="$map_name" 'index($2, key) {print $1}' "$meta" || true)
    
    if [[ -z "$id" ]] || [[ ${#id} -gt 8 ]]; then
	echo "No Atlas ID found for map: $map_name, skipping."
	return 0
    fi
    if [[ "$1" == *.mcool ]]; then
	out_file="${out_path}/${id}.mcool"
	ln -sf "$abs_path" "$out_file" || {
	    echo "Failed to create symlink for $abs_path to $out_file"
	    return 0
	}
    else
	echo "File format not recognized: $1"
	return 0
    fi
}

hic_paths=(
    "/mnt/ndata/karol/atlas_hic_public/main_collection/mcool/4DN"
    "/mnt/ndata/karol/atlas_hic_public/main_collection/mcool/ENCODE"
    "/mnt/ndata/karol/atlas_hic_public/main_collection/mcool/NCBI"
    "/mnt/ndata/karol/atlas_hic_public/main_collection/mcool/other"
    )

# Build master directory of symlinked .mcool files.
for p in "${hic_paths[@]}"; do
    echo "Processing directory: $p"
    if [[ -d "$p" ]]; then
	while read -r file; do
            generate_symlink "$file" "$symlink_path"
        done < <(find "$p" -type f -name "*.mcool" -print0 | xargs -0 -n1 echo)
    else
        echo "Directory does not exist: $p"
    fi
done

count=$(find "$symlink_path" -type l -name "*.mcool" | wc -l)
declare -i meta_lines
meta_lines=$(($(wc -l < "$meta") - 1))  # Subtract
diff=$((meta_lines - count))
echo "Symlinking completed. Total symlinked .mcool files: $count"
if [[ $diff -gt 0 ]]; then
    echo "Failed to symlink $diff .mcool files from metadata."
    echo "Please check input directories, metadata or map name for missing entries."
fi
# Report sucess  if diff is 0
if [[ $diff -eq 0 ]]; then
    echo "All atlas entries successfully symlinked."
fi

