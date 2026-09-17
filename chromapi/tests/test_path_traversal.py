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
    """The guard is enforced at _chrom_path, the single choke point all four readers share.

    Asserted on the string form, not on Path attributes: _chrom_path returns a str now
    that SUB_PQ may be an s3:// URI, and a URI is not a filesystem path. That change is
    also why the guard matters more than it did — join_uri() concatenates rather than
    resolving, so a ".." segment is not collapsed on the way out; it would reach the
    object store intact.
    """
    from services import subcomp

    with pytest.raises(HTTPException):
        subcomp._chrom_path("50kbp", "../../jobs/abc/pixels")

    ok = subcomp._chrom_path("50kbp", "chr1")
    assert isinstance(ok, str)
    assert ok.endswith("/50kbp/chr1.parquet")
    assert ".." not in ok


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


# --- validate_query_chrom ---------------------------------------------------------
# validate_chrom is path safety; validate_query_chrom is "does the database have it".
# chrY and chrM pass the first and must fail the second: before this check a chrY
# request was answered — 404 "No data found" on regions, 200 with data=[] on every
# /compartments endpoint — instead of being told the chromosome is not queryable.

from config import EXCLUDED_CHROMOSOMES, QUERY_CHROMOSOMES
from services.common import validate_query_chrom


def test_query_chromosome_set_is_the_autosomes_plus_x():
    assert QUERY_CHROMOSOMES == tuple(f"chr{i}" for i in range(1, 23)) + ("chrX",)
    assert set(EXCLUDED_CHROMOSOMES).isdisjoint(QUERY_CHROMOSOMES)


@pytest.mark.parametrize("good", QUERY_CHROMOSOMES)
def test_validate_query_chrom_accepts_every_query_chromosome(good):
    assert validate_query_chrom(good) == good


@pytest.mark.parametrize("excluded", EXCLUDED_CHROMOSOMES)
def test_validate_query_chrom_rejects_excluded_chromosomes_and_says_why(excluded):
    with pytest.raises(HTTPException) as exc:
        validate_query_chrom(excluded)
    assert exc.value.status_code == 400
    assert excluded in exc.value.detail
    assert "not part of the query database" in exc.value.detail
    assert "/bins/chromosomes" in exc.value.detail


@pytest.mark.parametrize("unknown", ["chr23", "chrMT", "chr0", "chrUn"])
def test_validate_query_chrom_rejects_unknown_but_well_formed_names(unknown):
    with pytest.raises(HTTPException) as exc:
        validate_query_chrom(unknown)
    assert exc.value.status_code == 400
    assert "chr1–chr22, chrX" in exc.value.detail


@pytest.mark.parametrize("bad", TRAVERSAL)
def test_validate_query_chrom_still_rejects_traversal(bad):
    with pytest.raises(HTTPException) as exc:
        validate_query_chrom(bad)
    assert exc.value.status_code == 400
