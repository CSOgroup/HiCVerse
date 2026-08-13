"""Regression tests for the two path/pattern injection bugs found in the pre-launch screen.

Both were reachable by an unauthenticated caller and both returned data rather than an
error, which is why neither showed up in normal use:

  1. `chrom` was a bare `str = Query(...)` on /compartments and was interpolated straight
     into {SUB_PQ}/{resolution}/{chrom}.parquet. Query params are not subject to FastAPI's
     path-segment rule, so `../../jobs/<id>/pixels` escaped SUB_PQ and chr_subcomp_mat
     returned the whole foreign file.

  2. `export_id` was interpolated into a glob *pattern*, where `*` and `?` are wildcards
     rather than data — `GET /exports/*/download` matched every export and returned the
     first one, with no ID to guess.

These assert the guards, not the file system: no data root is needed.
"""
import pytest
from fastapi import HTTPException

from services.common import validate_chrom


# --- validate_chrom -------------------------------------------------------------

TRAVERSAL = [
    "../../jobs/abc/pixels",     # the reported exploit: two levels up into JOBS_DIR
    "../../release2/secret",
    "..",
    "../chr1",
    "/etc/passwd",               # absolute path resets the Path join
    "chr1/../../etc/shadow",
    "chr1.parquet",              # a dot is enough to build a suffix elsewhere
    "chr*",                      # glob metacharacters
    "chr1\x00",                  # null byte
    "",
]


@pytest.mark.parametrize("bad", TRAVERSAL)
def test_validate_chrom_rejects_traversal(bad):
    with pytest.raises(HTTPException) as exc:
        validate_chrom(bad)
    assert exc.value.status_code == 400


@pytest.mark.parametrize("good", ["chr1", "chr22", "chrX", "chrY", "chrM", "chrMT"])
def test_validate_chrom_accepts_real_chromosomes(good):
    assert validate_chrom(good) == good


def test_chrom_path_is_confined_to_sub_pq():
    """The guard is enforced at _chrom_path, the single choke point all four readers share."""
    from services import subcomp

    with pytest.raises(HTTPException):
        subcomp._chrom_path("50kbp", "../../jobs/abc/pixels")

    ok = subcomp._chrom_path("50kbp", "chr1")
    assert ok.name == "chr1.parquet"
    assert ".." not in ok.parts


# --- export_id ------------------------------------------------------------------

def test_export_id_pattern_matches_minted_format():
    """The real format is uuid.uuid4().hex[:12] — a truncated hex string, not a UUID."""
    import uuid

    from routers.exports import EXPORT_ID_RE

    minted = uuid.uuid4().hex[:12]
    assert EXPORT_ID_RE.fullmatch(minted), "guard must accept IDs the exporter actually mints"


@pytest.mark.parametrize("bad", ["*", "?" * 12, "[a-z]*", "**", "../../etc", "", "a" * 13])
def test_export_id_pattern_rejects_glob_metacharacters(bad):
    from routers.exports import EXPORT_ID_RE

    assert not EXPORT_ID_RE.fullmatch(bad)


def test_download_export_rejects_wildcard(client):
    """End to end: the wildcard that used to return someone else's export now 400s."""
    r = client.get("/api/v1/exports/*/download")
    assert r.status_code == 400
