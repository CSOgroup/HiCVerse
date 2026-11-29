"""
Value columns of the contact table (neutral names; the normalisation behind `balanced` and
`oe` is recorded in the table, ICE in release 2).
"""

import polars as pl

VALUE_COLUMN_DTYPES = {
    "raw_count": pl.Int32,
    "balanced": pl.Float32,
    "oe": pl.Float32,
}

DEFAULT_VALUE_COLUMNS = ["oe"]
