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
    "Genome",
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
]

# Everything the AI attempts to complete, in display order: the accession-bearing
# AtlasEntry first, then the categoricals, then the remaining free-text fields.
SUBMISSION_FIELDS: list[str] = (
    ["AtlasEntry"]
    + CATEGORICAL_FIELDS
    + ["Treatment", "LabOfOrigin", "GeneticMod", "Hyperlink"]
)

# Submitter-provided data-file pointer. Not AI-completed and not part of the atlas
# metadata schema, so kept out of SUBMISSION_FIELDS and CURATION_COLUMNS — the curator
# uses the link to pull the file server-side at review time.
SUBMISSION_EXTRA_FIELDS: list[str] = ["FileLink", "FileFormat"]
FILE_FORMATS: list[str] = ["mcool", "hic", "pairs", "other"]

# Full submission record = AtlasID + completable fields + the data-file pointer.
ALL_SUBMISSION_FIELDS: list[str] = ["AtlasID"] + SUBMISSION_FIELDS + SUBMISSION_EXTRA_FIELDS

# Exact column order of MasterTable_curation_r2_revPending.csv (26 cols). Approved
# rows are appended with this header; columns a submitter doesn't provide are blank.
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
    "Genome",
    "Included_Trans_Contacts",
    "Hyperlink",
    "Assay",
    "RE_type",
    "Proc_Start_Data",
    "balanced_group",
    "ChromAPI_ID",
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
