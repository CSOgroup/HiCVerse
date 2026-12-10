"""Rebuild the intact-L1 → 10kbp-bin lookup consumed by chromAPI.

Writes `l1CHARITEintact_lookup_10kbp.json`, which `state.load()` reads into
`state.L1INTACT_LOOKUP` (144 entries today). Run it offline whenever the L1 reference
or the 10kbp bin table changes — the API only ever reads the generated JSON.

Not part of the chromapi runtime: `pandas` and `pybedtools` are NOT in
chromapi/requirements.txt, and pybedtools additionally needs a working bedtools binary.
Install those separately before running.

Inputs: the intact-L1 BED (L1 CHARITE database, hg38) and the 10 kbp bin table; output: the lookup JSON.

    python make_TE_lookup.py --l1-bed L1_intact.bed \
        --bins <META_DIR>/bin_tables/bins_10kbp.tsv \
        --out  <META_DIR>/lookup_tables/l1CHARITEintact_lookup_10kbp.json
"""
import argparse
import json

import pandas as pd
import pybedtools as pbt

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument('--l1-bed', required=True, help='intact-L1 BED (L1 CHARITE database, hg38)')
ap.add_argument('--bins', required=True, help='10 kbp bin table TSV (BinID, chrom, start, end; no header)')
ap.add_argument('--out', required=True, help='lookup JSON to write (chromapi reads it from META_DIR/lookup_tables)')
args = ap.parse_args()
intactL1, bins, path = args.l1_bed, args.bins, args.out

l1 = pd.read_csv(intactL1, sep='\t',
                    header=None, names=['chrom', 'start', 'end',
                                    'name', 'score', 'strand',
                                    'thickStart', 'thickEnd', 'itemRgb'])

binsdf = pd.read_csv(bins, sep='\t', header=None, names=['BinID', 'chrom', 'start', 'end'])

## Map bind to l1
bins_bed = pbt.BedTool.from_dataframe(binsdf[['chrom', 'start', 'end', 'BinID']]).sort()
l1_bed = pbt.BedTool.from_dataframe(
    l1[['chrom', 'start', 'end', 'name']]
).sort()
res = l1_bed.map(bins_bed, c=4, f=0.51, o='distinct').to_dataframe(
    names=['chrom', 'start', 'end', 'name', 'BinIDs']
)
# noy
res = res[~res['chrom'].str.endswith('Y')]
## nam


## export to json look up table
lookup = {}
# key as name and value as bin (it;'s one only). I used majority vote
for _, row in res.iterrows():
    name = row['name']
    bin_ids = row['BinIDs'].split(',')
    if len(bin_ids) == 1 and bin_ids[0] != '.':
        lookup[name] = int(bin_ids[0])

with open(path, 'w', encoding='utf-8') as f:
    json.dump(lookup, f, indent=4)
