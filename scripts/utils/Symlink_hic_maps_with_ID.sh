#!/bin/bash
# Symlink hic maps (hic format) to Atlas IDs.

# The purpose of this script is to create a master directory with symlinks to all Hi-C maps in .hic format.
# Each symlink will be named according to the Atlas Unique ID from metadata.
# This will facilitate easy access and organization of the maps.

# column 2 of metadata contains Atlas Unique ID.

# Make output directories if they don't exist
symlink_path="/mnt/ndata/karol/atlas_hic_public/master_hicMaps"
meta='/mnt/ndata/karol/projects/atlas/metadata/master/MasterTable_curation.csv'

if [[ ! -d "$symlink_path" ]]; then mkdir -p "$symlink_path"; fi
# remove lod symlinks if they exist
find "$symlink_path" -type l -name "*.hic" -exec rm {} \;

generate_symlink() {
    abs_path=$(realpath "$1")
    out_path="$symlink_path"

    # Get Atlas ID from metadata  to match to map name.
    # MIND that first two fields of the map name are ENOUGH to uniquely identify the map.
    map_name=$(basename "$1" | cut -d'.' -f1 | cut -d'_' -f1-2)
    
    id=$(awk -F',' -v key="$map_name" 'index($2, key) {print $1}' "$meta" || true) # Safe to ignore errors

    if [[ -z "$id" ]]; then
	echo "No Atlas ID found for map: $map_name, skipping."
	return
    fi
    if [[ "$1" == *.hic ]]; then
	out_file="${out_path}/${id}.hic"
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
    "/mnt/pdata/karol/atlas_hic/4DN"
    "/mnt/pdata/karol/atlas_hic/ENCODE"
    "/mnt/pdata/karol/atlas_hic/NCBI"
    "/mnt/pdata/karol/atlas_hic/other"
)

# Get all hic and mcool files from the directories and create symlinks.
for p in "${hic_paths[@]}"; do
    if [[ -d "$p" ]]; then
        find "$p" -type f \( -name "*.hic" \)\
	    | while read -r file; do
            generate_symlink "$file" "$symlink_path"
        done
    else
        echo "Directory does not exist: $p"
    fi
done

## Check how many files were symlinked.
count=$(find "$symlink_path" -type l -name "*.hic" | wc -l)
declare -i meta_lines
meta_lines=$(($(wc -l < "$meta") - 1))  # Subtract
diff=$((meta_lines - count))
echo "Symlinking completed. Total symlinked .hic files: $count"
if [[ $diff -gt 0 ]]; then
    echo "Failed to symlink $diff .hic files."
    echo "Please check input directories, metadata or map name for missing entries."
fi
# Report sucess  if diff is 0
if [[ $diff -eq 0 ]]; then
    echo "All .hic files from metadata were successfully symlinked."
fi


