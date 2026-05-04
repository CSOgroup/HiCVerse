"""
Load bin dump and generate bin table ref. for a given resolution. This is a one-time operation that generates a reference table for all subsequent processing steps.

"""
import os
import polars as pl

BIN_DUMP = '/mnt/pdata/karol/projects/cis_forAPI_50kbp/bin_table_raw.tsv'

df = pl.read_csv(
    BIN_DUMP,
    separator='\t',
has_header=False,
    new_columns=['chrom', 'start', 'end']).filter(
        ~pl.col('chrom').str.contains('chrM|chrY|chrMT')
    ).with_columns(
        bin_size = pl.col('end') - pl.col('start')
    ).filter(
        pl.col('bin_size') == 50000
    ).with_columns(
        pl.col('chrom').cast(pl.Categorical)
    ).with_row_count(name='BinID1').select(pl.exclude('bin_size'))

df.write_csv('/mnt/ndata/karol/atlas_api/data/atlas_parquet/cis/50kbp_bin_table.tsv',
             separator='\t',
             include_header=False)
