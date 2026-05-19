#!/bin/bash
# Author: Karol Piera
# email: karol.piera@unil.ch

# Organize compartment files in atlas master directory using atlas IDs.
# Symlink:
# - all compartment files (raw Calder output) to atlas IDs
# - all rank-corrected compartment domain files to atlas IDs
# - all rank-corrected binned compartment files to atlas IDs
set -euo pipefail

# Output directories (symlinks will be created here)
OUT_SUBCOMP="/mnt/ndata/karol/atlas_hic_public/master_subcomps/domains_unmod_id"
OUT_DOM="/mnt/ndata/karol/atlas_hic_public/master_subcomps/domains_rank_corrected_CANOVA"
OUT_BIN_50K="/mnt/ndata/karol/atlas_hic_public/master_subcomps/binned50kbp_rank_corrected"
OUT_BIN_10K="/mnt/ndata/karol/atlas_hic_public/master_subcomps/binned10kbp_rank_corrected"
meta="/mnt/ndata/karol/atlas_hic_public/metadata/metadata_freeze_2026-01-19"

symlink_to_atlas_name() {
    abs_path=$(realpath "$1")
    comp_name=$(basename "$1" .bed | cut -d'_' -f1-2)
    id=$(awk -F',' -v key="$comp_name" 'index($2, key) {print $1}' "$meta")
    out_path="$2"

    if [[ -z "$id" ]] || [[ ${#id} -gt 8 ]]; then
	echo "No Atlas ID found for map: $comp_name, skipping."
	return
    fi
    if [[ "$1" == *.bed ]]; then
	out_file="${out_path}/${id}.bed"
	ln -sfn "$abs_path" "$out_file"
    else
	echo "File format not recognized: $1"
	exit 1
    fi
}

symlink_by_atlas_id() {
	absolute_path="$1"
	id=$(basename "$absolute_path" .bed )
	output_dir="$2"
	if [[ -z "$id" ]] || [[ ${#id} -gt 8 ]]; then
		echo "No valid Atlas ID found for file: $absolute_path, skipping."
		return
	fi
	if [[ "$absolute_path" == *.bed ]]; then
		out_file="${output_dir}/${id}.bed"
		ln -sfn "$absolute_path" "$out_file"
	else
		echo "File format not recognized: $absolute_path"
		exit 1
	fi
}

symlink_bins() {
	absolute_path="$1"
	id=$(basename "$absolute_path" .bed | cut -d'_' -f1)
	output_dir="$2"
	if [[ -z "$id" ]] || [[ ${#id} -gt 8 ]]; then
		echo "No valid Atlas ID found for file: $absolute_path, skipping."
		return
	fi
	if [[ "$absolute_path" == *.bed ]]; then
		out_file="${output_dir}/${id}.bed"
		ln -s "$absolute_path" "$out_file"
	else
		echo "File format not recognized: $absolute_path"
		exit 1
	fi
}

# Main 
find "/mnt/ndata/karol/atlas_hic_public/master_subcomps/domains_unmod" -type f \( -name "*.bed" \)\
	| while read -r file; do
		symlink_to_atlas_name "$file" "$OUT_SUBCOMP"
	done
echo "Symlinking unomd. compartment domain files to Atlas IDs completed."

find "/mnt/ndata/karol/projects/atlas/data/syncd/atlas_main/subcomps_main_corrected/domains_CANOVA" -type f \( -name "*.bed" \)\
	| while read -r file; do
		symlink_by_atlas_id "$file" "$OUT_DOM"
done
echo "Symlinking rank-corrected domains to compartment to Atlas IDs completed."

# Symlink binned files:
find "/mnt/ndata/karol/projects/atlas/data/syncd/atlas_main/subcomps_main_corrected/binned_50kbp" -type f \( -name "*.bed" \)\
	| while read -r file; do
		symlink_bins "$file" "$OUT_BIN_50K"
done
echo "Symlinking 50 kbp binned rank-corrected compartments to Atlas IDs completed."

find "/mnt/ndata/karol/projects/atlas/data/syncd/atlas_main/subcomps_main_corrected/binned_10kbp" -type f \( -name "*.bed" \)\
	| while read -r file; do
		symlink_bins "$file" "$OUT_BIN_10K"
done
echo "Symlinking 10 kbp binned rank-corrected compartments to Atlas IDs completed."
