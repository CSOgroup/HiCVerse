"""Refuse query parameters that release 2 renamed, instead of ignoring them.

FastAPI drops query parameters an endpoint does not declare. So after AtlasOrgan became
AtlasTissue, a caller still sending `AtlasOrgan=Blood` got a perfectly ordinary 200 —
computed over every sample in the atlas, because the filter it asked for was discarded on
the way in. A wrong answer that looks right is worse than an error, and a saved
notebook or a bookmarked URL is exactly how someone hits it.

Middleware rather than a parameter on each endpoint: the old names appear on seven
handlers across four routers, and the failure this prevents is one of *forgetting* a
handler. Declaring them one by one reintroduces that risk on every endpoint added later.
"""
from fastapi import Request
from fastapi.responses import JSONResponse

# Old name -> what to use instead. AtlasOrgan and AtlasTissue held identical values in
# every one of release 2's 1040 rows; only the name changed.
RETIRED_QUERY_PARAMS = {
    "AtlasOrgan": "AtlasTissue",
    "AtlasOrgan_A": "AtlasTissue_A",
    "AtlasOrgan_B": "AtlasTissue_B",
    "group_a_AtlasOrgan": "group_a_AtlasTissue",
    "group_b_AtlasOrgan": "group_b_AtlasTissue",
    "organ": "tissue",
}


async def reject_retired_params(request: Request, call_next):
    retired = [p for p in request.query_params if p in RETIRED_QUERY_PARAMS]
    if retired:
        return JSONResponse(
            status_code=400,
            content={
                "detail": "; ".join(
                    f"{name} was removed in release 2 — use "
                    f"{RETIRED_QUERY_PARAMS[name]} instead"
                    for name in retired
                )
            },
        )
    return await call_next(request)
