# models/common.py
from typing import Literal
from enum import Enum

Resolution = Literal["10kbp", "50kbp", "100kbp"]

class TableFormat(str, Enum):
    parquet = "parquet"
    tsv = "tsv"
    gzip = "gzip"
    ndjson = "ndjson"
