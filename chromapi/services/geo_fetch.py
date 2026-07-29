"""
Fetch raw sample metadata from public repositories, given an accession.

Only NCBI GEO (GSE / GSM) is implemented; 4DN and ENCODE are stubbed for later. The
returned dict is unstructured raw text handed to the AI completion step — this module
does no mapping onto the hicVerse schema. Any network/parse failure returns None so
completion can still run on the submitter's free-text description alone.
"""
import re
import xml.etree.ElementTree as ET

import requests

from config import NCBI_API_KEY, NCBI_EMAIL

_EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
_TIMEOUT = 15  # seconds; the endpoint runs behind a concurrency guard already.

_GEO_RE = re.compile(r"(GS[EM]\d+)", re.IGNORECASE)
_4DN_RE = re.compile(r"(4DN[A-Z0-9]+)", re.IGNORECASE)
_ENCODE_RE = re.compile(r"(ENCSR[A-Z0-9]+)", re.IGNORECASE)


def detect_accession(text: str) -> tuple[str, str] | None:
    """Return (source, accession) parsed from free text, or None.

    AtlasEntry values often embed the accession (e.g. '4DNESxxx_..._Healthy'), so we
    scan the whole string rather than expecting a bare id.
    """
    if not text:
        return None
    m = _GEO_RE.search(text)
    if m:
        return "GEO", m.group(1).upper()
    m = _4DN_RE.search(text)
    if m:
        return "4DN", m.group(1).upper()
    m = _ENCODE_RE.search(text)
    if m:
        return "ENCODE", m.group(1).upper()
    return None


def _eutils_params(extra: dict) -> dict:
    params = dict(extra)
    if NCBI_API_KEY:
        params["api_key"] = NCBI_API_KEY
    if NCBI_EMAIL:
        params["email"] = NCBI_EMAIL
    params.setdefault("tool", "hicverse")
    return params


def _fetch_geo(accession: str) -> dict | None:
    """Resolve a GSE/GSM accession to its GEO DataSet summary via E-utilities."""
    # 1. esearch the gds database for the accession → UID.
    r = requests.get(
        f"{_EUTILS}/esearch.fcgi",
        params=_eutils_params({"db": "gds", "term": f"{accession}[ACCN]", "retmax": "1"}),
        timeout=_TIMEOUT,
    )
    r.raise_for_status()
    ids = ET.fromstring(r.text).findall(".//IdList/Id")
    if not ids:
        return None
    uid = ids[0].text

    # 2. esummary → structured docsum with title/summary/organism/etc.
    r = requests.get(
        f"{_EUTILS}/esummary.fcgi",
        params=_eutils_params({"db": "gds", "id": uid, "version": "2.0"}),
        timeout=_TIMEOUT,
    )
    r.raise_for_status()
    root = ET.fromstring(r.text)
    doc = root.find(".//DocumentSummary")
    if doc is None:
        return None

    def _text(tag: str) -> str:
        el = doc.find(tag)
        return (el.text or "").strip() if el is not None else ""

    return {
        "source": "GEO",
        "accession": accession,
        "title": _text("title"),
        "summary": _text("summary"),
        "organism": _text("taxon"),
        "gpl": _text("GPL"),
        "gse": _text("GSE"),
        "entry_type": _text("entryType"),
    }


def fetch_source_metadata(accession_or_text: str) -> dict | None:
    """Detect the source in the given text and fetch its raw metadata, or None."""
    hit = detect_accession(accession_or_text or "")
    if not hit:
        return None
    source, accession = hit
    try:
        if source == "GEO":
            return _fetch_geo(accession)
        # 4DN / ENCODE fetchers not yet implemented — fall back to description-only.
        return None
    except (requests.RequestException, ET.ParseError, ValueError):
        return None
