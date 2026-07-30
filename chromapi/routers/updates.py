"""
Home-page "Updates from hicVerse" feed.

Serves a plain JSON array read from UPDATES_FILE (a file in the data dir), so news can be
posted by editing that file on the server — no frontend rebuild. Never raises: a missing or
malformed file yields an empty list so the home page degrades gracefully.
"""
import json

from fastapi import APIRouter

from config import UPDATES_FILE

router = APIRouter(tags=["updates"])


@router.get(
    "",
    summary="Home-page updates feed",
    description="Return the list of site updates (date/title/text) shown on the landing page.",
)
def list_updates():
    try:
        data = json.loads(UPDATES_FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        return []
    return data if isinstance(data, list) else []
