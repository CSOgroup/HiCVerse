"""
Schemas for hic parquet files. 
"""

import polars as pl

VALUE_COLUMN_DTYPES = {
    "RawCount": pl.Int32,
    "BalancedCount": pl.Float32,
    "KR_OE": pl.Float32,
}

DEFAULT_VALUE_COLUMNS = ["KR_OE"]
