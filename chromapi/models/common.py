# models/common.py
"""Shared API types.

Single source of truth for the resolution and value-column enums, plus the base
model for passthrough response rows. Importing these everywhere (rather than
redefining per module) keeps the wire contract consistent.
"""
from typing import Literal
from enum import Enum

from pydantic import BaseModel, ConfigDict

# One resolution type for the whole API. Kept as a Literal (not an Enum) so callers
# work with bare strings — no `.value` juggling downstream.
Resolution = Literal["10kbp", "50kbp", "100kbp"]

# One value-column type. These match the Hi-C contact parquet column names verbatim
# (PascalCase passthrough — see PassthroughModel below).
ValueColumn = Literal["RawCount", "BalancedCount", "KR_OE"]


class TableFormat(str, Enum):
    parquet = "parquet"
    tsv = "tsv"
    gzip = "gzip"
    ndjson = "ndjson"


class PassthroughModel(BaseModel):
    """Base for response models whose rows pass DataFrame columns through verbatim.

    Naming convention (API-wide): Hi-C DataFrame columns keep their PascalCase names
    on the wire (`AtlasID`, `RawCount`, `KR_OE`); only API-derived / wrapper fields
    are snake_case (`gene_id`, `n_samples`, `data`). The frontend reads these column
    names directly, so the contract is documented, not rewritten.

    `extra="allow"` means any additional Polars column is still serialized: declaring
    a response_model documents the known columns without ever silently dropping one.
    """
    model_config = ConfigDict(extra="allow")
