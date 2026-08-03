"""Tier-1 tests for request-model validation (bounds + Literal enums)."""
import pytest
from pydantic import ValidationError

from models.pixels import PixelNeighborhoodRequest
from models.chrom import ChromosomeExportRequest


ANCHOR = {"chrom": "chr1", "start": 0, "end": 10}


def test_max_bin_distance_upper_bound():
    with pytest.raises(ValidationError):
        PixelNeighborhoodRequest(anchor=ANCHOR, samples=["X"], max_bin_distance=2_000_000)


def test_resolution_literal_rejects_bad_value():
    with pytest.raises(ValidationError):
        PixelNeighborhoodRequest(anchor=ANCHOR, samples=["X"], resolution="9kbp")


def test_pixel_request_defaults():
    req = PixelNeighborhoodRequest(anchor=ANCHOR, samples=["X"])
    assert req.resolution == "10kbp"
    assert req.max_bin_distance == 10


def test_chromosome_export_defaults():
    req = ChromosomeExportRequest(resolution="50kbp", chrom="chr1", atlas_ids=["SCA1"])
    assert req.values == ["RawCount", "BalancedCount", "KR_OE"]
    assert req.resolve_loci is True


def test_chromosome_export_bad_value_column_rejected():
    with pytest.raises(ValidationError):
        ChromosomeExportRequest(resolution="50kbp", chrom="chr1",
                                atlas_ids=["SCA1"], values=["NotAColumn"])
