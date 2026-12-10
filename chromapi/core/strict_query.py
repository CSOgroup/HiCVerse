"""Reject query parameters an endpoint does not declare.

FastAPI ignores unknown query parameters. For the cohort endpoints that is a trap: a
misspelt or unsupported filter (e.g. ``/metadata/filter?AtlasCellLineage=Lymphoid`` before
the endpoint accepted that name) is dropped without a word, and the caller gets the
whole atlas back instead of the cohort they asked for — then exports or aggregates it.

``reject_unknown_query_params`` is attached as a router-level dependency (see main.py) to
every router whose endpoints select samples by metadata. It compares the request's query
keys with the parameters the matched route declares (aliases included, nested
dependencies included) and answers 400 with the accepted names when anything is left
over. Routes are looked up once and cached.
"""
from __future__ import annotations

from fastapi import HTTPException, Request

# Query keys every endpoint tolerates: cache busters some clients append.
ALWAYS_ALLOWED = frozenset({"_"})

_ALLOWED_BY_ROUTE: dict[int, frozenset[str]] = {}


def _allowed(route) -> frozenset[str] | None:
    dependant = getattr(route, "dependant", None)
    if dependant is None:
        return None
    key = id(route)
    if key not in _ALLOWED_BY_ROUTE:
        _ALLOWED_BY_ROUTE[key] = frozenset(_query_names(dependant))
    return _ALLOWED_BY_ROUTE[key]


def _query_names(dependant) -> set[str]:
    """Query parameter names (aliases) declared by a route and all its sub-dependencies.

    Walked by hand: FastAPI's own flattening helper changed name between versions."""
    names, stack, seen = set(), [dependant], set()
    while stack:
        d = stack.pop()
        if id(d) in seen:
            continue
        seen.add(id(d))
        for f in getattr(d, "query_params", []) or []:
            names.add(getattr(f, "alias", None) or f.name)
        stack.extend(getattr(d, "dependencies", []) or [])
    return names


def _route_for(request: Request):
    route = request.scope.get("route")
    if route is not None:
        return route
    # Fallback: find the route by its endpoint (older Starlette does not set scope["route"]).
    endpoint = request.scope.get("endpoint")
    for r in getattr(request.app, "routes", []):
        if getattr(r, "endpoint", None) is endpoint:
            return r
    return None


async def reject_unknown_query_params(request: Request) -> None:
    route = _route_for(request)
    allowed = _allowed(route) if route is not None else None
    if allowed is None:
        return
    unknown = sorted(set(request.query_params.keys()) - allowed - ALWAYS_ALLOWED)
    if unknown:
        accepted = ", ".join(sorted(allowed)) or "(none)"
        raise HTTPException(
            400,
            f"Unknown query parameter(s): {', '.join(unknown)}. "
            f"This endpoint accepts: {accepted}. Parameter names are case-sensitive.",
        )
