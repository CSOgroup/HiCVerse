# models/submission.py
"""
Schema for the community sample-submission system.

A submitter fills these fields on the website (optionally auto-completed by the AI
endpoint), the row is stored in SQLite as `pending`, and once a curator approves it
the biology/provenance fields are appended to the curation CSV. Pipeline-computed
columns (ChromAPI_ID, CalderRunType, balanced_group, Proc_Start_Data, and all QC /
mcool columns) are assigned during the atlas rebuild, never by a submitter.
"""
from pydantic import BaseModel, Field

# Fields a human/AI can meaningfully fill for a new sample, in display order.
# AtlasID is auto-assigned (next in collection) and is not AI-completed.
CATEGORICAL_FIELDS: list[str] = [
    "AtlasSampleGroup",
    "AtlasSampleType",
    "AtlasSampleSubtype",
    "AtlasTissue",
    "AtlasGermline",
    "AtlasCellLineage",
    "AtlasCellType",
    "AtlasCellSubtype",
    "DiseaseType",
    "CancerType",
    "TCGAcode",
    "Source",
    "Included_Trans_Contacts",
    "Assay",
    "RE_type",
]

FREE_TEXT_FIELDS: list[str] = [
    "AtlasEntry",
    "Treatment",
    "LabOfOrigin",
    "GeneticMod",
    "Hyperlink",
    "PaperDOI",
]

# Everything the AI attempts to complete, in display order: the accession-bearing
# AtlasEntry first, then the categoricals, then the remaining free-text fields.
SUBMISSION_FIELDS: list[str] = (
    ["AtlasEntry"]
    + CATEGORICAL_FIELDS
    + ["Treatment", "LabOfOrigin", "GeneticMod", "Hyperlink", "PaperDOI"]
)

# Submitter-provided data-file pointer. Not AI-completed and not part of the atlas
# metadata schema, so kept out of SUBMISSION_FIELDS and CURATION_COLUMNS — the curator
# uses the link to pull the file server-side at review time.
SUBMISSION_EXTRA_FIELDS: list[str] = ["FileLink", "FileFormat"]
FILE_FORMATS: list[str] = ["mcool", "hic", "pairs", "other"]

# Full submission record = AtlasID + completable fields + the data-file pointer.
ALL_SUBMISSION_FIELDS: list[str] = ["AtlasID"] + SUBMISSION_FIELDS + SUBMISSION_EXTRA_FIELDS

# Exact column order of MasterTable_curation_r2_revPending.csv (28 cols). Approved rows
# are appended positionally with this header, so this list is not documentation — it is
# the row layout, and it has to match the file byte for byte.
#
# It had drifted. The file gained PaperDOI at position 22 and NewAtlasID at 28 while this
# list still described 26 columns, so an approval would have written Assay into the
# PaperDOI column and shifted every technical field one place left, with the last two
# dropped. Nothing would have raised: csv.writer is happy to append a short row.
#
# Columns a submitter does not provide (CalderRunType, Proc_Start_Data, balanced_group,
# NewAtlasID — all assigned during processing) stay blank, which is why they belong here
# but not in SUBMISSION_FIELDS.
#
# ChromAPI_ID is not here at all any more. It is a backend addressing detail assigned by
# the build, its authority is lookup_tables/AtlasID_to_chromAPI.json, and a curation file
# carrying a second copy could only ever disagree with it — which the release-2 master
# did, for all 1040 samples. Dropped from the CSV and from this layout together.
CURATION_COLUMNS: list[str] = [
    "AtlasID",
    "AtlasEntry",
    "AtlasSampleGroup",
    "AtlasSampleType",
    "AtlasSampleSubtype",
    "AtlasTissue",
    "AtlasGermline",
    "AtlasCellLineage",
    "AtlasCellType",
    "AtlasCellSubtype",
    "DiseaseType",
    "CancerType",
    "TCGAcode",
    "CalderRunType",
    "Treatment",
    "LabOfOrigin",
    "GeneticMod",
    "Source",
    # Retired from collection: everything served is hg38, so a submitter has nothing to
    # choose, and InputHicData already records the source assembly. The column stays in
    # this list because the list is a POSITIONAL row layout for the curation CSV —
    # removing it here would shift every column after it. It is written blank now, and
    # goes for real when the master is next regenerated.
    "Genome",
    "Included_Trans_Contacts",
    "Hyperlink",
    "PaperDOI",
    "Assay",
    "RE_type",
    "Proc_Start_Data",
    "balanced_group",
    "NewAtlasID",
]


class CompleteRequest(BaseModel):
    """Body for POST /submissions/complete — the 'Complete with AI' button."""
    accession: str = Field("", description="AtlasEntry / GEO (GSE, GSM) accession to fetch.")
    description: str = Field("", description="Free-text description of the sample for context.")
    submitter_email: str = Field(..., description="Required — light abuse guard.")
    partial: dict[str, str] = Field(default_factory=dict, description="Fields already filled in.")


class SubmissionCreate(BaseModel):
    """Body for POST /submissions — persist a pending submission."""
    submitter_email: str = Field(..., description="Contact for the submission.")
    description: str = Field("", description="Free-text description of the sample.")
    fields: dict[str, str] = Field(default_factory=dict, description="Metadata field values.")
    provenance: dict[str, str] = Field(
        default_factory=dict,
        description="Per-field origin: fetched | inferred | vocab | novel | manual.",
    )
