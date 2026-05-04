"""
Build .pq architecture for a given resolution.
- load raw and join with ICE norm.
- for 1Mb we build one pq per sample, for 10kb we build one pq per chromosome per sample.
"""
import gc
from joblib import Parallel, delayed

import os 
import glob 
import pandas as pd
import polars as pl

# Load tsv files.
RAW_COUNTS = '/mnt/pdata/karol/projects/cis_forAPI_50kbp/raw'
BALANCED_COUNTS = '/mnt/pdata/karol/projects/cis_forAPI_50kbp/ice'
OUT_DIR = '/mnt/ndata/karol/atlas_api/data/atlas_parquet/cis/50kbp'
os.makedirs(OUT_DIR, exist_ok=True)


## save to fp_path
apiIDs = pl.read_csv(fp_path, separator='\t', has_header=True, columns=['apiID', 'AtlasID'])
CHROMS = [ f'chr{i}' for i in range(1, 23)] + ['chrX']

# Get atlasID by basename
ids = [
    os.path.basename(f).split('.zst')[0]\
    for f in glob.glob(os.path.join(BALANCED_COUNTS, '*.zst'))
]
# completed = [
#     os.path.basename(f).split('.parquet')[0]\
#     for f in glob.glob(os.path.join(OUT_DIR, '*.parquet'))
# ]
#to_proc = [i for i in ids if i not in completed]

## Re-write bin table manipualtio with no pandas
B  = pl.read_csv(bins,
                    separator='\t',
                    has_header=False,
                    new_columns=['BinID', 'chrom', 'start', 'end']).with_columns(
    pl.col('chrom').cast(pl.Categorical)
                    )

def load_hic_data(atlas_id):
    """
    Load clean tsv files for given atlas_id, join raw and balanced counts, and filter out chrY and chrM.
    """
    schema = {
        'chrom1': pl.Utf8,
        'start1': pl.Int32,
        'end1': pl.Int32,
        'chrom2': pl.Utf8,
        'start2': pl.Int32,
        'end2': pl.Int32,
        'RawCount': pl.Int32
    }
    
    schema_balanced = { 
        'chrom1': pl.Utf8,
        'start1': pl.Int32,
        'end1': pl.Int32,
        'chrom2': pl.Utf8,
        'start2': pl.Int32,
        'end2': pl.Int64,
        'BalancedCount': pl.Float64
    }
    
    return pl.read_csv(os.path.join(RAW_COUNTS, f"{atlas_id}.zst"),
                       separator='\t',
                       has_header=False,
                          schema_overrides=schema,
                          null_values=['NA', 'NaN', 'nan', 'Inf', '-Inf'],
                            new_columns=['chrom1', 'start1', 'end1',
                                         'chrom2', 'start2', 'end2',
                                         'RawCount']
    ).join(
        pl.read_csv(os.path.join(BALANCED_COUNTS, f"{atlas_id}.zst"),
                          separator='\t',
                          has_header=False,
                            schema_overrides=schema_balanced,
                          infer_schema_length=5000,
                              null_values=['NA', 'NaN', 'nan', 'Inf', '-Inf'],
                             new_columns=['chrom1', 'start1', 'end1',
                                            'chrom2', 'start2', 'end2',
                                            'BalancedCount']
          ),
        on=['chrom1', 'start1', 'end1',
            'chrom2', 'start2', 'end2'],
        how='inner',
        suffix='_balanced'
    ).filter(
        (pl.col('chrom1') != 'chrY') & (pl.col('chrom2') != 'chrY') & (pl.col('chrom1') != 'chrM') & (pl.col('chrom2') != 'chrM')
    ).with_columns(
        pl.col('chrom1').cast(pl.Categorical),
        pl.col('chrom2').cast(pl.Categorical)
    )

def map_to_bin_table(df, bins):
    """Map chrom, start, end to BinID using bin table."""
    return df.join(bins.rename(
        {
            'chrom': 'chrom1',
            'start': 'start1',
            'end': 'end1'
        }
        
    ), on=['chrom1', 'start1', 'end1'],
                  how='left').rename({'BinID': 'BinID1'}).join(bins.rename(
        {
            'chrom': 'chrom2',
            'start': 'start2',
            'end': 'end2'
        }
    ), on=['chrom2', 'start2', 'end2'], how='left').rename({'BinID': 'BinID2'}).with_columns(
        ## what format to cast for optimal sotrage
        pl.col('BinID1').cast(pl.Int32),
        pl.col('BinID2').cast(pl.Int32)
    ).drop_nulls(subset=['BinID1', 'BinID2'])  # drop rows where mapping failed

def generate_sample_pq(df: pl.DataFrame,
                       atlas_id: str,
                     atlas_api_id: int,
                     out_dir: str,
                     bin_size: int = 10_000,
                     ctu_band: int = 100_000) -> str:
    """
    Generate per-sample Parquet file for given sample/atlas.

    Parameters
    ----------
    df : pl.DataFrame
        Must contain columns: 'BinID1', 'BinID2', 'RawCount', 'BalancedCount'
    atlas_id : str
        Sample/atlas ID for naming the output file
    atlas_api_id : int
        Atlas API ID for the sample. Int instead of string to save space in storage and speed up queries.
    out_dir : str
        Output directory
    bin_size : int, default 10_000
        Resolution in base pairs
    ctu_band : int, default 100_000
        CTU band size for row grouping / fast queries

    Returns
    -------
    str
        Path to generated Parquet file
    """

    # Required columns
    required_cols = ['BinID1', 'BinID2', 'RawCount', 'BalancedCount']
    missing = set(required_cols) - set(df.columns)
    if missing:
        raise ValueError(f"Missing columns in df: {missing}")

    # Compute distance and CTU band
    df = (
        df.select(required_cols)
          .with_columns([
              (pl.col('BinID2') - pl.col('BinID1')).alias('distance').cast(pl.Int32),
              ((pl.col('BinID2') - pl.col('BinID1')) * bin_size // ctu_band).alias('band_id').cast(pl.Int32),
              pl.lit(atlas_api_id).alias('atlas_id').cast(pl.Int32)
          ])
    )

    # Ensure correct dtypes for storage
    df = df.with_columns([
        pl.col('BinID1').cast(pl.Int32),
        pl.col('BinID2').cast(pl.Int32),
        pl.col('RawCount').cast(pl.Int32),
        pl.col('BalancedCount').cast(pl.Float32),
        pl.col('distance').cast(pl.Int32),
        pl.col('band_id').cast(pl.Int32),
        pl.col('atlas_id').cast(pl.Int32)
    ])

    # Output Parquet path
    pq_path = os.path.join(out_dir, f"{atlas_id}.parquet")

    # Write Parquet with ZSTD compression and pyarrow backend
    df.sort(['band_id', 'BinID1', 'BinID2']).write_parquet(
        pq_path,
        compression='zstd',
        use_pyarrow=True
    )

    return pq_path

def proc_sam(atlas_id, atlas_api_id, bins, out_dir):
    df = load_hic_data(atlas_id)
    df = map_to_bin_table(df, bins)
    pq_path = generate_sample_pq(df, atlas_id, atlas_api_id, out_dir)
    del df
    gc.collect()
    return pq_path

## sort to_proc
atlas_ids = M["AtlasID"].to_list()
api_ids = M["apiID"].to_list()
mapping = dict(zip(atlas_ids, api_ids))
## select first 3 for testign
map3 = dict(list(mapping.items())[:3])

# zip with atlas_id and apiID

## re-write with updated function and dict
n_jobs = 3
results = Parallel(n_jobs=n_jobs)(
        delayed(proc_sam)(atlas_id, atlas_api_id, B, OUT_DIR) for atlas_id, atlas_api_id in mapping.items()
    )

## How to load pq and build for 50kbp anrchitecture where we have by chrom pq group files with CTU bands?

## For loading, we can read the Parquet file into a Polars DataFrame and then filter by chromosome and distance as needed. For building the 50kbp architecture, we can modify the `generate_pq_arch` function to include a 'chrom' column and then write separate Parquet files for each chromosome. We can also include a 'band_id' column to group interactions into CTU bands for faster queries.

