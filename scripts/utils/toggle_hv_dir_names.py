#!/usr/bin/env python3
"""
Toggle per-sample output directory names between AtlasEntry and AtlasID, in place.

Scans a directory for immediate subdirectories (e.g. CALDER per-sample output
dirs like <AtlasEntry>/{sub_compartments,sub_domains}/...) and renames each one
from one naming scheme to the other, using an exact match against a curation
table's AtlasID/AtlasEntry columns. Run once to go AtlasEntry -> AtlasID; run
again with --from/--to swapped to toggle back.

Usage:
  # Dry run (default) — report matches/unmatched, no filesystem changes
  python3 toggle_hv_dir_names.py --dir data/calder_out --curation MasterTable_curation.csv \\
      --from AtlasEntry --to AtlasID

  # Apply renames in place
  python3 toggle_hv_dir_names.py --dir data/calder_out --curation MasterTable_curation.csv \\
      --from AtlasEntry --to AtlasID --apply

  # Toggle back
  python3 toggle_hv_dir_names.py --dir data/calder_out --curation MasterTable_curation.csv \\
      --from AtlasID --to AtlasEntry --apply
"""
import argparse
import csv
import re
from pathlib import Path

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
    p.add_argument('-d', '--dir', required=True, help='Directory whose immediate subdirectories will be renamed')
    p.add_argument('-m', '--curation', required=True, help='Curation CSV with AtlasID + AtlasEntry columns')
    p.add_argument('--from', dest='from_scheme', required=True, choices=['AtlasID', 'AtlasEntry'],
                   help='Naming scheme the subdirectories currently use')
    p.add_argument('--to', dest='to_scheme', required=True, choices=['AtlasID', 'AtlasEntry'],
                   help='Naming scheme to rename them to')
    p.add_argument('--apply', action='store_true', help='Actually rename; default is dry run')
    args = p.parse_args()

    if args.from_scheme == args.to_scheme:
        raise SystemExit(f'Error: --from and --to must differ (both were {args.from_scheme!r})')

    entry_to_id, id_to_entry = load_curation_maps(Path(args.curation))
    lookup = entry_to_id if args.from_scheme == 'AtlasEntry' else id_to_entry

    root = Path(args.dir)
    dirs = sorted(p for p in root.iterdir() if p.is_dir())
    print(f'Found {len(dirs)} subdirectories in {root}')

    planned, already, missing = [], [], []
    for d in dirs:
        name = d.name

        is_already_to = (ATLASID_RE.match(name) is not None) if args.to_scheme == 'AtlasID' else (name in id_to_entry.values())
        if is_already_to:
            already.append(name)
            continue

        resolved = lookup.get(name)
        if resolved:
            planned.append((d, resolved))
        else:
            missing.append(name)

    print(f'\nTo rename: {len(planned)}')
    print(f'Already {args.to_scheme}: {len(already)}')
    print(f'Missing (no {args.from_scheme} match): {len(missing)}')

    if planned:
        print('\nRename mapping (old -> new):')
        for d, resolved in planned:
            print(f'  {d.name} -> {resolved}')
    if missing:
        print(f'\nUnmatched directories (no exact {args.from_scheme} match — will NOT be renamed):')
        for name in missing:
            print(f'  {name}')

    if not args.apply:
        print('\n[DRY RUN] no directories changed. Re-run with --apply to perform renames.')
    else:
        renamed = 0
        for d, resolved in planned:
            dest = d.with_name(resolved)
            if dest.exists():
                print(f'  [skip] {dest.name} already exists, not overwriting')
                continue
            d.rename(dest)
            renamed += 1
        print(f'\nRenamed {renamed}/{len(planned)} directories.')

    if missing:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
