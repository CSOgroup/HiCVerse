"""Contract tests for the self-hosted reference annotations.

These run against the real shipped assets (chromapi/assets/hg38/) rather than a
fixture: they are committed to the repo, small, and deterministic, so testing the
actual data is both possible and more useful than testing a stand-in.

The field-name assertions matter more than they look. Each renderer has a *different* primary coordinate field, inherited from what
UCSC's REST API returned per track: genes use txStart/txEnd, cytobands use
chromStart/chromEnd. The renderer falls back (`gene.txStart ?? gene.chromStart`),
so getting this wrong does not raise — it silently shifts every gene to 0. Hence
pinning the exact field names here.
"""

GENES = "/api/v1/annotations/genes"
CYTO = "/api/v1/annotations/cytobands"

# BRCA1, hg38: chr17:43,044,294-43,125,364 on the minus strand.
BRCA1_CHROM, BRCA1_START, BRCA1_END = "chr17", 43_044_294, 43_125_364


def test_genes_returns_the_fields_the_renderer_reads(client):
    res = client.get(GENES, params={"chrom": BRCA1_CHROM, "start": BRCA1_START, "end": BRCA1_END})
    assert res.status_code == 200
    rows = res.json()
    assert rows, "expected at least one gene in the BRCA1 locus"
    assert set(rows[0]) == {"chrom", "txStart", "txEnd", "name", "name2", "strand"}


def test_genes_finds_brca1_at_its_known_locus(client):
    res = client.get(GENES, params={"chrom": BRCA1_CHROM, "start": BRCA1_START, "end": BRCA1_END})
    hits = [r for r in res.json() if r["name2"] == "BRCA1"]
    assert hits
    assert all(r["strand"] == "-" for r in hits)
    assert all(r["chrom"] == "chr17" for r in hits)


def test_genes_filters_by_region(client):
    """A window on another chromosome must not return BRCA1."""
    res = client.get(GENES, params={"chrom": "chr1", "start": 0, "end": 1_000_000})
    assert res.status_code == 200
    assert all(r["chrom"] == "chr1" for r in res.json())
    assert not [r for r in res.json() if r["name2"] == "BRCA1"]


def test_genes_overlap_is_not_containment(client):
    """A window strictly inside BRCA1 must still return it.

    Containment semantics would make long genes vanish exactly when you zoom in on
    them, which is the opposite of useful.
    """
    mid = (BRCA1_START + BRCA1_END) // 2
    res = client.get(GENES, params={"chrom": BRCA1_CHROM, "start": mid, "end": mid + 100})
    assert [r for r in res.json() if r["name2"] == "BRCA1"]


def test_genes_results_are_position_sorted(client):
    res = client.get(GENES, params={"chrom": "chr21", "start": 0, "end": 20_000_000})
    starts = [r["txStart"] for r in res.json()]
    assert starts == sorted(starts)


def test_genes_unknown_chrom_is_empty_not_error(client):
    res = client.get(GENES, params={"chrom": "chrNope", "start": 0, "end": 1_000})
    assert res.status_code == 200
    assert res.json() == []


def test_genes_empty_region_is_empty_list(client):
    """Telomeric start of chr1 — real coordinates, no genes."""
    res = client.get(GENES, params={"chrom": "chr1", "start": 0, "end": 10_000})
    assert res.status_code == 200
    assert res.json() == []


def test_genes_rejects_start_after_end(client):
    res = client.get(GENES, params={"chrom": "chr1", "start": 500, "end": 100})
    assert res.status_code == 400


def test_genes_rejects_negative_start(client):
    res = client.get(GENES, params={"chrom": "chr1", "start": -1, "end": 100})
    assert res.status_code == 422


def test_genes_requires_chrom(client):
    assert client.get(GENES, params={"start": 0, "end": 100}).status_code == 422


def test_genes_has_no_result_cap(client):
    """UCSC's REST API capped at maxItemsOutput=500; the local one must not.

    The client's partial-coverage bookkeeping was deleted on the strength of this,
    so if a cap ever reappeared genes would silently go missing off-screen.
    """
    res = client.get(GENES, params={"chrom": "chr1", "start": 0, "end": 50_000_000})
    assert len(res.json()) > 500


def test_cytobands_returns_expected_fields(client):
    res = client.get(CYTO, params={"chrom": "chr1"})
    assert res.status_code == 200
    rows = res.json()
    assert rows
    assert set(rows[0]) == {"chrom", "chromStart", "chromEnd", "name", "gieStain"}


def test_cytobands_cover_the_whole_chromosome(client):
    """The ideogram draws the full chromosome, so bands must start at 0 and be contiguous."""
    rows = client.get(CYTO, params={"chrom": "chr1"}).json()
    assert rows[0]["chromStart"] == 0
    for prev, nxt in zip(rows, rows[1:]):
        assert prev["chromEnd"] == nxt["chromStart"]


def test_cytobands_include_a_centromere(client):
    """gieStain 'acen' marks the centromere — the ideogram renders it specially."""
    rows = client.get(CYTO, params={"chrom": "chr1"}).json()
    assert any(r["gieStain"] == "acen" for r in rows)


def test_cytobands_unknown_chrom_is_empty_not_error(client):
    res = client.get(CYTO, params={"chrom": "chrNope"})
    assert res.status_code == 200
    assert res.json() == []
