"""Error responses that do not leak internals to the caller.

Twelve handlers used to return the exception text straight to the client, as
``HTTPException(500, str(e))`` or ``f"Internal error: {str(e)}"``. That reads as harmless
until you look at what the exceptions actually say: a Polars failure embeds the absolute
path of the parquet it could not read, so a 500 handed out ``DATA_ROOT``, the shard
layout, and which files exist. Paired with a path-traversal attempt it upgrades a blind
probe into an enumerable one — a 500 naming a path means the file was reached, a 404
means it was not.

The distinction this module encodes:

  * **4xx is the contract.** A caller sent something wrong and needs to know what —
    "Missing required BEDPE columns: chrom2, start2" is the API being useful. Those
    messages are authored by us and stay.
  * **5xx is our problem.** The caller can do nothing with the detail, and the detail
    describes our filesystem. It goes to the log; the caller gets an opaque message.

Use ``raise internal_error(e, "regionSlice")`` in place of a bare 500. The context string
is what you will grep the logs for, so name the operation, not the module.
"""
from __future__ import annotations

import logging

from fastapi import HTTPException

logger = logging.getLogger("chromapi.errors")

GENERIC_DETAIL = "Internal error while processing the request."


def internal_error(exc: Exception, context: str) -> HTTPException:
    """Log `exc` with a traceback and return an HTTPException safe to send back.

    Returns rather than raises so the call site keeps an explicit ``raise``, which
    preserves the traceback chain and reads correctly to anyone scanning the handler.
    """
    # .exception() captures the traceback; only valid inside an except block, which is
    # the only place this is called from.
    logger.exception("%s failed: %s", context, type(exc).__name__)
    return HTTPException(status_code=500, detail=GENERIC_DETAIL)
