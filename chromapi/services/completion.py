"""
AI-assisted metadata completion — the core of the "Complete with AI" button.

Flow: fetch raw repository metadata for the accession (best-effort) + take the
submitter's free-text description, ask Claude to map them onto the hicVerse schema
with the controlled vocabulary injected, then deterministically snap every categorical
field back onto an allowed value or flag it as novel. The LLM is never trusted to stay
in-vocab — the snap step is what makes this a validation layer rather than a guess.

This module is deliberately free of any FastAPI/HTTP concern so it can back an MCP tool
later with no change.
"""
import json

from config import ANTHROPIC_API_KEY, COMPLETION_DRY_RUN, COMPLETION_MODEL
from models.submission import CATEGORICAL_FIELDS, FREE_TEXT_FIELDS, SUBMISSION_FIELDS
from services import geo_fetch
from services.vocab import get_vocabulary, snap_to_vocab


class CompletionUnavailable(RuntimeError):
    """Raised when the feature is not configured (no API key, no dry-run)."""


def is_available() -> bool:
    return bool(ANTHROPIC_API_KEY) or COMPLETION_DRY_RUN


def _build_system_prompt(vocab: dict[str, list[str]]) -> str:
    lines = [
        "You are a curator's assistant for hicVerse, a harmonised Hi-C sample atlas.",
        "Map the provided sample information onto the metadata schema below.",
        "",
        "Rules:",
        "- For CATEGORICAL fields you MUST choose from the listed allowed values verbatim.",
        "  If none fits, return an empty string for that field — never invent a new term.",
        "- For FREE-TEXT fields, write a concise, factual value or an empty string.",
        "- Only fill a field you can justify from the input; leave the rest empty.",
        "- Return every field key, even when the value is an empty string.",
        "",
        "CATEGORICAL fields and their allowed values:",
    ]
    for f in CATEGORICAL_FIELDS:
        allowed = vocab.get(f, [])
        lines.append(f"- {f}: {', '.join(allowed) if allowed else '(no known values)'}")
    lines.append("")
    lines.append("FREE-TEXT fields (write plainly, no vocabulary constraint):")
    lines.append("- " + ", ".join(FREE_TEXT_FIELDS))
    return "\n".join(lines)


def _build_user_content(raw: dict | None, description: str, partial: dict) -> str:
    blocks = []
    if raw:
        blocks.append("Repository metadata (fetched):\n" + json.dumps(raw, indent=2))
    if description.strip():
        blocks.append("Submitter description:\n" + description.strip())
    filled = {k: v for k, v in (partial or {}).items() if v and str(v).strip()}
    if filled:
        blocks.append("Fields the submitter already provided:\n" + json.dumps(filled, indent=2))
    if not blocks:
        blocks.append("(No accession metadata or description provided.)")
    return "\n\n".join(blocks)


def _completion_tool() -> dict:
    """A forced tool whose input schema is the completable metadata row."""
    props = {f: {"type": "string"} for f in SUBMISSION_FIELDS}
    return {
        "name": "submit_metadata",
        "description": "Return the completed hicVerse metadata fields.",
        "input_schema": {
            "type": "object",
            "properties": props,
            "required": SUBMISSION_FIELDS,
        },
    }


# --- dry-run heuristic (no LLM) --------------------------------------------------
# Deterministic keyword → vocabulary guesses, enough to exercise fetch + snapping + UI.
_ASSAY_KEYWORDS = [
    ("micro-c", "Micro-C"), ("microc", "Micro-C"),
    ("intact", "intactHi-C"),
    ("in situ", "insituHi-C"), ("insitu", "insituHi-C"), ("in-situ", "insituHi-C"),
    ("dnase", "DNaseHi-C"),
    ("dilution", "DilutionHi-C"),
]
_DISEASE_KEYWORDS = [
    ("covid", "COVID"), ("sars-cov", "COVID"),
    ("progeria", "Progeria"), ("hgps", "Progeria"),
    ("cancer", "Cancer"), ("tumor", "Cancer"), ("tumour", "Cancer"),
    ("carcinoma", "Cancer"), ("leukemia", "Cancer"), ("leukaemia", "Cancer"),
    ("lymphoma", "Cancer"), ("sarcoma", "Cancer"), ("melanoma", "Cancer"),
    ("healthy", "Healthy"), ("normal", "Healthy"), ("control", "Healthy"),
]


def _mock_ai_fields(raw: dict | None, description: str, partial: dict) -> dict:
    """Produce a flat {field: value} guess without calling the LLM, for dry runs."""
    text = " ".join(
        str(v) for v in [
            (raw or {}).get("title", ""),
            (raw or {}).get("summary", ""),
            (raw or {}).get("organism", ""),
            description,
        ]
    ).lower()

    fields: dict[str, str] = {}
    for kw, value in _ASSAY_KEYWORDS:
        if kw in text:
            fields["Assay"] = value
            break
    for kw, value in _DISEASE_KEYWORDS:
        if kw in text:
            fields["DiseaseType"] = value
            break

    src = (raw or {}).get("source")
    if src == "GEO":
        fields["Source"] = "NCBI"
        acc = (raw or {}).get("accession", "")
        if acc:
            fields["Hyperlink"] = f"https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc={acc}"
    elif src in ("4DN", "ENCODE"):
        fields["Source"] = src
    return fields


def _call_claude(system: str, user: str, tool: dict) -> dict:
    # Imported lazily so the app starts even without the anthropic package/key.
    import anthropic

    client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
    resp = client.messages.create(
        model=COMPLETION_MODEL,
        max_tokens=1500,
        system=system,
        tools=[tool],
        tool_choice={"type": "tool", "name": tool["name"]},
        messages=[{"role": "user", "content": user}],
    )
    for block in resp.content:
        if getattr(block, "type", None) == "tool_use" and block.name == tool["name"]:
            return dict(block.input)
    raise RuntimeError("Model did not return the expected tool call.")


def complete_metadata(accession: str, description: str, partial: dict) -> dict:
    """Return {field: {"value": str, "source": str}} for every completable field.

    source ∈ {fetched, inferred, vocab, novel, manual, empty}:
      - manual: the submitter already provided it (left untouched, wins over AI)
      - vocab:  categorical value snapped onto an allowed term
      - novel:  categorical value with no confident vocabulary match (needs review)
      - inferred: free-text value the model produced
      - fetched: (reserved) value taken verbatim from repository metadata
      - empty:  no value
    Raises CompletionUnavailable if no API key is configured.
    """
    if not is_available():
        raise CompletionUnavailable("AI completion is not configured on this server.")

    vocab = get_vocabulary()
    raw = geo_fetch.fetch_source_metadata(accession or "")

    if not ANTHROPIC_API_KEY and COMPLETION_DRY_RUN:
        # Keyless dry run: keyword heuristic instead of the model.
        ai_fields = _mock_ai_fields(raw, description or "", partial or {})
    else:
        system = _build_system_prompt(vocab)
        user = _build_user_content(raw, description or "", partial or {})
        ai_fields = _call_claude(system, user, _completion_tool())

    partial = partial or {}
    result: dict[str, dict] = {}
    for f in SUBMISSION_FIELDS:
        submitted = str(partial.get(f, "") or "").strip()
        if submitted:
            # The submitter's own input always wins over the AI suggestion.
            result[f] = {"value": submitted, "source": "manual"}
            continue

        value = str(ai_fields.get(f, "") or "").strip()
        if not value:
            result[f] = {"value": "", "source": "empty"}
        elif f in CATEGORICAL_FIELDS:
            snapped, source = snap_to_vocab(f, value)
            result[f] = {"value": snapped, "source": source}
        else:
            result[f] = {"value": value, "source": "inferred"}

    return {"raw_fetched": bool(raw), "fields": result}
