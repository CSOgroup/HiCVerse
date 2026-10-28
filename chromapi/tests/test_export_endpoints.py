"""HTTP-level validation for the export routers.

test_request_validation.py exercises the pydantic models directly; these go through
the API and assert the *status code* a caller actually sees, which is the contract
the frontend codes against.

Every case here is reachable without a broker: each one is rejected before the
handler reaches .apply_async()/.delay(). The happy paths are deliberately absent —
they queue a Celery task and would need Redis.

require_export_key is a no-op in tests: with EXPORT_API_KEYS unset the registry is
empty, so the gate returns "anonymous" without touching Redis.
"""

PIXEL = "/api/v1/exports/pixels"


def _region_body(**overrides):
    body = {
        "atlas_ids": ["SCA1"],
        "chrom": "chr1",
        "start": 0,
        "end": 1_000_000,
        "resolution": "10kbp",
    }
    body.update(overrides)
    return body


# ── Region-mode pixel export ────────────────────────────────────────────────

def test_region_rejects_start_after_end(client):
    res = client.post(f"{PIXEL}/region", json=_region_body(start=500, end=100))
    assert res.status_code == 400


def test_region_rejects_start_equal_to_end(client):
    """The check is start >= end, so an empty region is invalid too."""
    res = client.post(f"{PIXEL}/region", json=_region_body(start=100, end=100))
    assert res.status_code == 400


def test_region_rejects_empty_sample_group(client):
    res = client.post(f"{PIXEL}/region", json=_region_body(atlas_ids=[]))
    assert res.status_code == 400


def test_region_rejects_whitespace_only_ids(client):
    """Blank entries are stripped, which must leave an empty group -> 400, not a query."""
    res = client.post(f"{PIXEL}/region", json=_region_body(atlas_ids=["", "  "]))
    assert res.status_code == 400


def test_region_rejects_over_cap_group(client):
    """10kbp caps at 200 samples (PIXEL_EXPORT_LIMITS).

    The cap is checked before the existence check, so synthetic IDs are fine here —
    this must be the 400 for "too many", not the 404 for "unknown".
    """
    too_many = [f"SCA{i:05d}" for i in range(201)]
    res = client.post(f"{PIXEL}/region", json=_region_body(atlas_ids=too_many))
    assert res.status_code == 400
    assert "Too many samples" in res.json()["detail"]


def test_region_unknown_atlas_id_is_404_not_500(client):
    res = client.post(f"{PIXEL}/region", json=_region_body(atlas_ids=["SCA_NOPE"]))
    assert res.status_code == 404
    assert "SCA_NOPE" in res.json()["detail"]


def test_region_rejects_bad_resolution(client):
    res = client.post(f"{PIXEL}/region", json=_region_body(resolution="9kbp"))
    assert res.status_code == 422


def test_region_rejects_negative_start(client):
    res = client.post(f"{PIXEL}/region", json=_region_body(start=-1))
    assert res.status_code == 422


def test_region_rejects_missing_field(client):
    body = _region_body()
    del body["chrom"]
    assert client.post(f"{PIXEL}/region", json=body).status_code == 422


# ── BEDPE loop-mode pixel export ────────────────────────────────────────────

def test_loops_rejects_non_10kbp_resolution(client):
    """50kbp is a valid Resolution but unsupported here, so it is a 400 not a 422."""
    res = client.post(
        f"{PIXEL}/loops",
        files={"file": ("loops.bedpe", b"chr1\t0\t10\tchr1\t100\t110\n", "text/plain")},
        data={"chrom": "chr1", "resolution": "50kbp", "atlas_ids": ["SCA1"]},
    )
    assert res.status_code == 400


def test_loops_rejects_bad_resolution_with_422(client):
    res = client.post(
        f"{PIXEL}/loops",
        files={"file": ("loops.bedpe", b"chr1\t0\t10\tchr1\t100\t110\n", "text/plain")},
        data={"chrom": "chr1", "resolution": "9kbp", "atlas_ids": ["SCA1"]},
    )
    assert res.status_code == 422


def test_loops_rejects_missing_file(client):
    res = client.post(
        f"{PIXEL}/loops",
        data={"chrom": "chr1", "resolution": "10kbp", "atlas_ids": ["SCA1"]},
    )
    assert res.status_code == 422


# ── Job status / download ───────────────────────────────────────────────────

def test_download_unknown_job_is_404(client):
    res = client.get(f"{PIXEL}/does-not-exist/download")
    assert res.status_code == 404


# ── Chromosome export ───────────────────────────────────────────────────────

def test_export_limits_reports_all_caps(client):
    """The UI reads this to keep its pickers and buttons in step with what the backend accepts."""
    res = client.get("/api/v1/exports/limits")
    assert res.status_code == 200
    body = res.json()
    assert set(body) == {"chromosome", "pixel_export", "query", "heatmap"}
    assert body["pixel_export"]["10kbp"] == 200
    assert body["query"]["max_samples"] >= 1
    # The visualization page gates "Load sample heatmap" on this; it must be the cap the
    # heatmap endpoint enforces, not a copy that can drift.
    from config import MAX_HEATMAP_CELLS
    assert body["heatmap"]["max_cells"] == MAX_HEATMAP_CELLS


def test_chromosome_export_rejects_bad_resolution(client):
    res = client.post(
        "/api/v1/exports/chromosome",
        json={"resolution": "9kbp", "chrom": "chr1", "atlas_ids": ["SCA1"]},
    )
    assert res.status_code == 422


def test_chromosome_export_rejects_bad_value_column(client):
    res = client.post(
        "/api/v1/exports/chromosome",
        json={
            "resolution": "50kbp",
            "chrom": "chr1",
            "atlas_ids": ["SCA1"],
            "values": ["NotAColumn"],
        },
    )
    assert res.status_code == 422


def test_chromosome_export_rejects_missing_atlas_ids(client):
    res = client.post(
        "/api/v1/exports/chromosome",
        json={"resolution": "50kbp", "chrom": "chr1"},
    )
    assert res.status_code == 422


def test_chromosome_export_rejects_empty_group(client):
    res = client.post(
        "/api/v1/exports/chromosome",
        json={"resolution": "50kbp", "chrom": "chr1", "atlas_ids": []},
    )
    assert res.status_code == 400


def test_chromosome_export_rejects_over_cap_group(client):
    """50kbp caps at 250 (CHR_EXPORT_LIMITS).

    This has to be a synchronous 400. The cap was previously only enforced inside
    the Celery task, so the caller got a task_id and had to poll to discover the
    job had failed — unlike the pixel export, which rejects it immediately.
    """
    too_many = [f"SCA{i:05d}" for i in range(251)]
    res = client.post(
        "/api/v1/exports/chromosome",
        json={"resolution": "50kbp", "chrom": "chr1", "atlas_ids": too_many},
    )
    assert res.status_code == 400
    assert "Too many samples" in res.json()["detail"]
