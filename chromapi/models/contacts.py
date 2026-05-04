# models/contacts.py
from pydantic import BaseModel

class ContactRecord(BaseModel):
    chrom1: str
    start1: int
    end1: int
    chrom2: str
    start2: int
    end2: int
    dist: int
    band_id: int
    raw_count: float | None
    balanced_count: float | None
    kr_oe: float | None
    atlas_id: str
