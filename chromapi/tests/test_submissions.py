

# ---------------------------------------------------------------------------
# Curation CSV layout
# ---------------------------------------------------------------------------

def test_curation_columns_are_unique_and_cover_the_submission_fields():
    """CURATION_COLUMNS is a row layout, not documentation.

    services/submissions.py builds an approved row positionally from this list and
    appends it to MasterTable_curation_r2_revPending.csv. When the file gained PaperDOI
    and NewAtlasID and this list did not, an approval wrote Assay into the PaperDOI
    column and shifted every technical field one place left — csv.writer appends a short
    row without complaint, so nothing raised and nothing looked wrong until someone read
    the file.

    The file itself is not in the repo (data/ is gitignored and CI runs dataless), so
    this asserts what can be checked without it: no duplicate positions, and every field
    a submitter can fill has somewhere to land.
    """
    from models.submission import CURATION_COLUMNS, SUBMISSION_FIELDS

    assert len(CURATION_COLUMNS) == len(set(CURATION_COLUMNS)), "duplicate column"

    missing = [f for f in SUBMISSION_FIELDS if f not in CURATION_COLUMNS]
    assert not missing, f"submitted fields with no column to write to: {missing}"


def test_paper_doi_is_collected_and_has_a_column():
    """Samples are findable by the paper that published them, so the DOI is submitted."""
    from models.submission import (
        ALL_SUBMISSION_FIELDS,
        CURATION_COLUMNS,
        SUBMISSION_FIELDS,
    )

    assert "PaperDOI" in SUBMISSION_FIELDS
    assert "PaperDOI" in ALL_SUBMISSION_FIELDS
    assert "PaperDOI" in CURATION_COLUMNS
