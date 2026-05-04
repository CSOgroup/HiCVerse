import polars as pl

bins = '/mnt/ndata/karol/atlas_api/data/pq_database/bin_tables/bins_100kbp.tsv'
b = pl.read_csv(bins,
                    separator='\t',
                    has_header=False,
                    new_columns=['BinID', 'chrom', 'start', 'end']).with_columns(
    pl.col('chrom').cast(pl.Categorical)
)
## stor as pq
pq_path = '/mnt/ndata/karol/atlas_api/data/pq_database/bin_tables/bins_100kbp.parquet'
b.write_parquet(pq_path)

