#!/usr/bin/env python3
"""
Rename CALDER (or any) BED files from <AtlasEntry>.bed -> <AtlasID>.bed
using an exact match against the AtlasEntry column of a curation table.

Usage:
  # Dry run (default) — report matches/unmatched, no filesystem changes
  python3 rename_beds_to_atlasid.py --bed_dir data/raw_calder --curation release2/curation_master_release2.csv

  # Apply renames (copies into --out_dir, originals untouched)
  python3 rename_beds_to_atlasid.py --bed_dir data/raw_calder --curation release2/curation_master_release2.csv \\
      --out_dir data/calder_renamed --apply
"""
import argparse
import csv
import shutil
from pathlib import Path


def load_entry_to_id(curation_path: Path) -> dict[str, str]:
    mapping = {}
    with curation_path.open(newline='') as fh:
        reader = csv.reader(fh)
        header = next(reader)
        aid_idx = header.index('AtlasID')
        entry_idx = header.index('AtlasEntry')
        for row in reader:
            mapping[row[entry_idx]] = row[aid_idx]
    return mapping


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--bed_dir', required=True, help='Directory of <AtlasEntry>.bed[.gz] files')
    p.add_argument('--curation', required=True, help='Curation CSV with AtlasID + AtlasEntry columns')
    p.add_argument('--out_dir', default=None, help='Destination for renamed copies (required with --apply)')
    p.add_argument('--apply', action='store_true', help='Actually copy+rename; default is dry run')
    args = p.parse_args()

    entry_to_id = load_entry_to_id(Path(args.curation))
    bed_dir = Path(args.bed_dir)

    bed_files = sorted(list(bed_dir.glob('*.bed')) + list(bed_dir.glob('*.bed.gz')))
    print(f'Found {len(bed_files)} bed files in {bed_dir}')

    matched = []
    unmatched = []
    for f in bed_files:
        name = f.name[:-len('.bed.gz')] if f.name.endswith('.bed.gz') else f.name[:-len('.bed')]
        suffix = '.bed.gz' if f.name.endswith('.bed.gz') else '.bed'
        aid = entry_to_id.get(name)
        if aid:
            matched.append((f, aid, suffix))
        else:
            unmatched.append(f.name)

    print(f'\nMatched:   {len(matched)}')
    print(f'Unmatched: {len(unmatched)}')
    if matched:
        print('\nRename mapping (old -> new):')
        for f, aid, suffix in matched:
            print(f'  {f.name} -> {aid}{suffix}')
    if unmatched:
        print('\nUnmatched files (no exact AtlasEntry match — will NOT be renamed):')
        for name in unmatched:
            print(f'  {name}')

    if not args.apply:
        print('\n[DRY RUN] no files changed. Re-run with --apply --out_dir <dir> to perform renames.')
        return

    if not args.out_dir:
        raise SystemExit('Error: --out_dir is required with --apply')

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    for f, aid, suffix in matched:
        dest = out_dir / f'{aid}{suffix}'
        shutil.copy2(f, dest)

    print(f'\nCopied {len(matched)} renamed files to {out_dir}')


if __name__ == '__main__':
    main()
