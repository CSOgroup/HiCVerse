"""Download embargo: hold back the harmonised files until the HiCVerse papers are published.

Two switches in config.py (both read from the environment, both off by default):

  DOWNLOADS_EMBARGO  file downloads — .mcool maps, CALDER subcompartment BEDs, the presigned
                     download manifest, whole-chromosome subcompartment CSV dumps.
  EXPORTS_EMBARGO    the bulk export jobs (chromosome and pixel exports, their downloads).

Interactive queries are never gated: the point is that the atlas stays explorable through
the web app and the API while bulk copies of the files wait for publication.

A gated route answers 403 with a JSON body the frontend and scripts can recognise:
    {"detail": "...", "embargo": true, "contact": "..."}

The flags are read through the config module at call time (``config.DOWNLOADS_EMBARGO``),
so tests can monkeypatch them without reloading anything.
"""
from __future__ import annotations

from fastapi import Request
from fastapi.responses import JSONResponse

import config

NOTICE = ("Data downloads (.mcool maps, subcompartments, metadata table) will be available upon "
          "publication of the HiCVerse papers. Until then, explore the atlas in the web app and "
          "through the API.")
EXPORTS_NOTICE = ("Bulk exports will be available upon publication of the HiCVerse papers. Until then, "
                  "explore the atlas in the web app and through the query API.")


class EmbargoError(Exception):
    """Raised by the dependencies below; rendered as a 403 by ``embargo_handler``."""

    def __init__(self, detail: str):
        super().__init__(detail)
        self.detail = detail


def _contact() -> str:
    return config.SITE_CONTACT or "see the About page of the HiCVerse web app"


def require_downloads_open() -> None:
    """FastAPI dependency for file-download routes."""
    if config.DOWNLOADS_EMBARGO:
        raise EmbargoError(NOTICE)


def require_exports_open() -> None:
    """FastAPI dependency for bulk export routes."""
    if config.EXPORTS_EMBARGO:
        raise EmbargoError(EXPORTS_NOTICE)


async def embargo_handler(request: Request, exc: EmbargoError) -> JSONResponse:
    return JSONResponse(status_code=403,
                        content={"detail": exc.detail, "embargo": True, "contact": _contact()},
                        headers={"Cache-Control": "no-store"})


def site_config() -> dict:
    """What the web app needs to know about the deployment's download policy."""
    return {
        "downloads_embargo": bool(config.DOWNLOADS_EMBARGO),
        "exports_embargo": bool(config.EXPORTS_EMBARGO),
        "embargo_notice": NOTICE if config.DOWNLOADS_EMBARGO else "",
        "contact": config.SITE_CONTACT,
        "regions_enabled": bool(getattr(config, "REGIONS_ENABLED", False)),
    }
