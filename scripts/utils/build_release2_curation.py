#!/usr/bin/env python3
"""
Assemble the release2 curation table.

Merge model (see project memory: HiCVerse release2 metadata assembly):
  release1 curation columns (cols 1-26 of MasterTable_full_metadata.csv)
    <- overridden by master_mapq30_update.csv rows (by AtlasID; reprocessed maps)
    <- overridden/added by curation_claude_master.csv rows (by AtlasID; new samples
       + reused dropped-ID replacements)
    -> minus excluded AtlasIDs:
         - RELEASE3-FASTQ dispositions in mapq30_tracker.tsv (no usable data yet)
         - AtlasEntries whose replacement input in samplesheet_main_nf_batch6_mapqunfilt.csv
           is a raw HiC-Pro matrix (*.raw.matrix.*) — excluded per curation decision

Output: release2/curation_master_release2.csv (26 curation columns, sorted by AtlasID)
"""
import argparse
import csv
import re
from pathlib import Path

CURATION_NCOLS = 26


def read_curation_rows(path: Path, ncols: int = CURATION_NCOLS) -> dict[str, list[str]]:
    with path.open(newline='') as fh:
        reader = csv.reader(fh)
        header = next(reader)
        rows = {}
        for row in reader:
            rows[row[0]] = row[:ncols]
    return rows, header[:ncols]


def release3_fastq_ids(tracker_path: Path) -> set[str]:
    ids = set()
    with tracker_path.open(newline='') as fh:
        reader = csv.reader(fh, delimiter='\t')
        header = next(reader)
        for row in reader:
            if row[2] == 'RELEASE3-FASTQ':
                ids.add(row[0])
    return ids


def raw_matrix_atlas_ids(batch6_path: Path, curation: dict, mapq30: dict) -> set[str]:
    """AtlasEntries in batch6_mapqunfilt whose input file is a raw HiC-Pro matrix,
    resolved to AtlasID via lookup in curation_claude_master / master_mapq30_update."""
    entry_to_id = {}
    for table in (curation, mapq30):
        for aid, row in table.items():
            entry_to_id[row[1]] = aid  # row[1] = AtlasEntry

    ids = set()
    unmatched = []
    with batch6_path.open(newline='') as fh:
        reader = csv.reader(fh)
        next(reader)  # header
        for row in reader:
            if not row:
                continue
            sample_id, file_path = row[0], row[1]
            if 'raw.matrix' in file_path:
                aid = entry_to_id.get(sample_id)
                if aid:
                    ids.add(aid)
                else:
                    unmatched.append(sample_id)
    if unmatched:
        print(f'  [WARN] raw-matrix entries with no AtlasID match: {unmatched}')
    return ids


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--release1', default='/home/kpiera/syncd/hicverse/data/metadata/MasterTable_full_metadata.csv')
    p.add_argument('--curation_claude_master',
                    default='/home/kpiera/syncd/hicverse/data/metadata/release2/curation_claude_master.csv')
    p.add_argument('--master_mapq30_update',
                    default='/home/kpiera/syncd/hicverse/data/metadata/release2/master_mapq30_update.csv')
    p.add_argument('--mapq30_tracker',
                    default='/home/kpiera/syncd/hicverse/data/metadata/release2/mapq30_tracker.tsv')
    p.add_argument('--batch6_mapqunfilt',
                    default='/home/kpiera/syncd/hicverse/data/metadata/release2/samplesheet_main_nf_batch6_mapqunfilt.csv')
    p.add_argument('--out',
                    default='/home/kpiera/syncd/hicverse/data/metadata/release2/curation_master_release2.csv')
    args = p.parse_args()

    release1, header = read_curation_rows(Path(args.release1))
    curation, _ = read_curation_rows(Path(args.curation_claude_master))
    mapq30, _ = read_curation_rows(Path(args.master_mapq30_update))

    print(f'release1 rows:              {len(release1)}')
    print(f'curation_claude_master rows: {len(curation)}')
    print(f'master_mapq30_update rows:   {len(mapq30)}')

    merged = dict(release1)
    overridden_by_mapq30 = set(mapq30) & set(merged)
    merged.update(mapq30)
    added_by_curation = set(curation) - set(merged)
    overridden_by_curation = set(curation) & set(merged)
    merged.update(curation)

    print(f'overridden by master_mapq30_update: {len(overridden_by_mapq30)}')
    print(f'overridden by curation_claude_master: {len(overridden_by_curation)}')
    print(f'added new by curation_claude_master:  {len(added_by_curation)}')

    excl_release3 = release3_fastq_ids(Path(args.mapq30_tracker))
    excl_raw_matrix = raw_matrix_atlas_ids(Path(args.batch6_mapqunfilt), curation, mapq30)
    excluded = excl_release3 | excl_raw_matrix

    print(f'\nExcluding {len(excl_release3)} RELEASE3-FASTQ ids: {sorted(excl_release3)}')
    print(f'Excluding {len(excl_raw_matrix)} raw-matrix-input ids: {sorted(excl_raw_matrix)}')

    missing = excluded - set(merged)
    if missing:
        print(f'  [WARN] exclusion ids not found in merged table: {sorted(missing)}')

    for aid in excluded:
        merged.pop(aid, None)

    print(f'\nFinal release2 curation table: {len(merged)} rows')

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open('w', newline='') as fh:
        writer = csv.writer(fh)
        writer.writerow(header)
        for aid in sorted(merged, key=lambda x: int(re.sub(r'\D', '', x) or 0)):
            writer.writerow(merged[aid])

    print(f'Written: {out_path}')


if __name__ == '__main__':
    main()
