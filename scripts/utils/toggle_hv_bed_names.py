#!/usr/bin/env python3
"""
Toggle CALDER (or any) BED filenames between AtlasEntry and AtlasID, in place.

Scans a directory for both .bed and .bed.gz files and renames them from one
naming scheme to the other, using an exact match against a curation table's
AtlasID/AtlasEntry columns. Run once to go AtlasEntry -> AtlasID; run again
with --from/--to swapped to toggle back.

Usage:
  # Dry run (default) — report matches/unmatched, no filesystem changes
  python3 toggle_hv_bed_names.py --dir data/raw_calder --curation MasterTable_curation.csv \\
      --from AtlasEntry --to AtlasID

  # Apply renames in place
  python3 toggle_hv_bed_names.py --dir data/raw_calder --curation MasterTable_curation.csv \\
      --from AtlasEntry --to AtlasID --apply

  # Toggle back
  python3 toggle_hv_bed_names.py --dir data/raw_calder --curation MasterTable_curation.csv \\
      --from AtlasID --to AtlasEntry --apply
"""
import argparse
import csv
import re
from pathlib import Path

EXTS = ['.bed.gz', '.bed']  # longest-suffix first, so .bed.gz is matched before .bed
ATLASID_RE = re.compile(r'^SCA\d{5}$')


def load_curation_maps(curation_path: Path) -> tuple[dict[str, str], dict[str, str]]:
    entry_to_id = {}
    id_to_entry = {}
    with curation_path.open(newline='') as fh:
        reader = csv.reader(fh)
        header = next(reader)
        aid_idx = header.index('AtlasID')
        entry_idx = header.index('AtlasEntry')
        for row in reader:
            aid, entry = row[aid_idx], row[entry_idx]
            entry_to_id[entry] = aid
            id_to_entry[aid] = entry
    return entry_to_id, id_to_entry


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('-d', '--dir', required=True, help='Directory of .bed/.bed.gz files')
    p.add_argument('-m', '--curation', required=True, help='Curation CSV with AtlasID + AtlasEntry columns')
    p.add_argument('--from', dest='from_scheme', required=True, choices=['AtlasID', 'AtlasEntry'],
                   help='Naming scheme the files currently use')
    p.add_argument('--to', dest='to_scheme', required=True, choices=['AtlasID', 'AtlasEntry'],
                   help='Naming scheme to rename them to')
    p.add_argument('--apply', action='store_true', help='Actually rename; default is dry run')
    args = p.parse_args()

    if args.from_scheme == args.to_scheme:
        raise SystemExit(f'Error: --from and --to must differ (both were {args.from_scheme!r})')

    entry_to_id, id_to_entry = load_curation_maps(Path(args.curation))
    lookup = entry_to_id if args.from_scheme == 'AtlasEntry' else id_to_entry

    bed_dir = Path(args.dir)
    files = sorted(f for ext in EXTS for f in bed_dir.glob(f'*{ext}'))
    print(f'Found {len(files)} .bed/.bed.gz files in {bed_dir}')

    planned, already, missing = [], [], []
    for f in files:
        ext = next(e for e in EXTS if f.name.endswith(e))
        name = f.name[:-len(ext)]

        is_already_to = (ATLASID_RE.match(name) is not None) if args.to_scheme == 'AtlasID' else (name in id_to_entry.values())
        if is_already_to:
            already.append(f.name)
            continue

        resolved = lookup.get(name)
        if resolved:
            planned.append((f, resolved, ext))
        else:
            missing.append(f.name)

    print(f'\nTo rename: {len(planned)}')
    print(f'Already {args.to_scheme}: {len(already)}')
    print(f'Missing (no {args.from_scheme} match): {len(missing)}')

    if planned:
        print('\nRename mapping (old -> new):')
        for f, resolved, ext in planned:
            print(f'  {f.name} -> {resolved}{ext}')
    if missing:
        print(f'\nUnmatched files (no exact {args.from_scheme} match — will NOT be renamed):')
        for name in missing:
            print(f'  {name}')

    if not args.apply:
        print('\n[DRY RUN] no files changed. Re-run with --apply to perform renames.')
    else:
        renamed = 0
        for f, resolved, ext in planned:
            dest = f.with_name(f'{resolved}{ext}')
            if dest.exists():
                print(f'  [skip] {dest.name} already exists, not overwriting')
                continue
            f.rename(dest)
            renamed += 1
        print(f'\nRenamed {renamed}/{len(planned)} files.')

    if missing:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
