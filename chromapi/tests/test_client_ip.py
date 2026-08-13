"""Client-IP extraction (core/access_log.py).

This is load-bearing beyond logging: the AI-completion and submission rate limits are
keyed on it, so getting it wrong means either a limiter that anyone can bypass by
sending a header, or a forged access log.

X-Forwarded-For is a list appended to by each hop, so the *leftmost* entry is whatever
the client sent and is fully attacker-controlled. The rightmost is written by the hop
closest to us — Traefik — and is the TCP peer it actually saw.
"""
from unittest.mock import Mock

from core.access_log import client_ip


def _req(xff: str | None, peer: str | None = "10.0.0.7"):
    r = Mock()
    r.headers = {"x-forwarded-for": xff} if xff is not None else {}
    r.client = Mock(host=peer) if peer else None
    return r


def test_uses_rightmost_entry_not_leftmost():
    """The exact bypass this guards: a client prepending a fake hop."""
    assert client_ip(_req("1.2.3.4, 9.8.7.6")) == "9.8.7.6"


def test_forged_chain_cannot_shift_the_result():
    """However many hops a caller invents, the real one is still last."""
    forged = ", ".join(f"1.2.3.{i}" for i in range(20))
    assert client_ip(_req(f"{forged}, 9.8.7.6")) == "9.8.7.6"


def test_rotating_the_forged_value_does_not_change_the_key():
    """If it did, a limiter keyed on this would be bypassable per request."""
    a = client_ip(_req("11.11.11.11, 9.8.7.6"))
    b = client_ip(_req("22.22.22.22, 9.8.7.6"))
    assert a == b == "9.8.7.6"


def test_single_entry_is_used_as_is():
    """Covers Traefik replacing rather than appending — same answer either way."""
    assert client_ip(_req("9.8.7.6")) == "9.8.7.6"


def test_whitespace_and_empty_entries_tolerated():
    assert client_ip(_req("  1.2.3.4 ,   , 9.8.7.6  ")) == "9.8.7.6"


def test_falls_back_to_peer_without_the_header():
    assert client_ip(_req(None)) == "10.0.0.7"


def test_empty_header_falls_back_to_peer():
    assert client_ip(_req("   ")) == "10.0.0.7"


def test_no_header_and_no_peer_is_not_an_error():
    assert client_ip(_req(None, peer=None)) == "-"
