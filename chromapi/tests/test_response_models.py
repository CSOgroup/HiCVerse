"""Tier-1 (dataless) tests for the PascalCase-passthrough response contract.

These guard the exact bug class we hit: a response_model that silently drops a
column, or rejects the real payload. No app, no state, no data — just the models.
"""
from models.pixels import PixelNeighborhoodRecord
from models.responses import SubcompRecord
from models.promoters import PromoterHeatmapResponse


def test_passthrough_keeps_undeclared_columns():
    # `band_bucket` is NOT a declared field; extra="allow" must keep it on the wire.
    row = {"AtlasID": "SCA1", "anchor_bin_id": 5, "BinID1": 5, "BinID2": 7,
           "KR_OE": 1.4, "band_bucket": "far"}
    dumped = PixelNeighborhoodRecord.model_validate(row).model_dump(mode="json")
    assert dumped["band_bucket"] == "far"      # extra survives -> no silent drop
    assert set(row) <= set(dumped)             # nothing lost


def test_nullable_value_columns_tolerated():
    # NaN/Inf are cleaned to null upstream; the model must accept None without raising.
    SubcompRecord.model_validate({"AtlasID": "X", "chrom": "chr1",
                                  "start": 0, "end": 10, "Rank": None})


def test_heatmap_response_keeps_joined_metadata_columns():
    # The heatmap rows carry joined metadata (AtlasCellType, DiseaseType, ...) that
    # the model does NOT declare — a strict model would drop them and break the UI.
    row = {"AtlasID": "SCA1", "target_bin": 9, "relative_bin": 4,
           "KR_OE": 1.2, "log2_KR_OE": 0.26,
           "AtlasCellType": "GM12878", "DiseaseType": "healthy"}
    resp = {"gene_id": "GENE1", "filters": {"AtlasCellType": "GM12878"},
            "n_samples": 1, "max_bin_distance": 50, "data": [row]}
    dumped = PromoterHeatmapResponse.model_validate(resp).model_dump(mode="json")
    assert dumped["data"][0]["AtlasCellType"] == "GM12878"
    assert dumped["data"][0]["DiseaseType"] == "healthy"
