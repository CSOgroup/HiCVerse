"""Browser caching for large, rarely changing JSON responses.

The metadata table (~1.35 MB) was downloaded again on every full page load: the response carried no
Cache-Control and no validator. With these headers a browser reuses its copy for `max_age` seconds,
then revalidates with If-None-Match and receives a 304 (a few bytes) unless the content changed.

The ETag is a hash of the exact response bytes, so it is right even if DATA_VERSION was not bumped
after a metadata change: changed content always gets a new tag.
"""
from __future__ import annotations

import hashlib

from fastapi import Request
from fastapi.responses import JSONResponse, Response


def json_with_etag(request: Request, content, max_age: int = 300) -> Response:
    resp = JSONResponse(content)
    etag = '"' + hashlib.sha256(resp.body).hexdigest()[:32] + '"'
    headers = {"ETag": etag, "Cache-Control": f"public, max-age={max_age}"}
    inm = request.headers.get("if-none-match", "")
    if etag in [t.strip().removeprefix("W/") for t in inm.split(",") if t.strip()]:
        return Response(status_code=304, headers=headers)
    resp.headers.update(headers)
    return resp
