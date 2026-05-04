## test reading parquet file with pyarrow
import pyarrow.parquet as pq
import polars as pl
path = '/mnt/ndata/karol/hicVerse/data/atlas_parquet/cis/100kbp/SCA00003/chr11.parquet'
path2 = '/mnt/ndata/karol/hicVerse/data/pq_database/cis_50kbp/chr11/chr11_group01.parquet'
df = pl.read_parquet(path)
df2 = pl.scan_parquet(path2).filter(pl.col("ChromAPI_ID") == 0).collect()
