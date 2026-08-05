"""The home-page updates feed must never raise.

It reads a JSON file that is edited by hand on the server and is gitignored, so it
travels differently from the code and has already been malformed in production once
(see the deploy runbook's note about repairing the VM's copy). The contract is that
a missing, unreadable, malformed, or wrongly-shaped file degrades to [] rather than
turning the landing page into a 500.

UPDATES_FILE is bound into the router's namespace at import, so it is patched there
rather than on config.
"""
import json

import pytest

import routers.updates as updates


@pytest.fixture
def updates_file(monkeypatch, tmp_path):
    """Point the router at a temp file and hand it back for the test to write."""
    path = tmp_path / "updates.json"
    monkeypatch.setattr(updates, "UPDATES_FILE", path)
    return path


def test_valid_feed_is_returned(client, updates_file):
    payload = [{"date": "2026-08-05", "title": "Release 2", "text": "1042 samples."}]
    updates_file.write_text(json.dumps(payload), encoding="utf-8")

    res = client.get("/api/v1/updates")
    assert res.status_code == 200
    assert res.json() == payload


def test_missing_file_returns_empty_list(client, updates_file):
    assert not updates_file.exists()
    res = client.get("/api/v1/updates")
    assert res.status_code == 200
    assert res.json() == []


def test_malformed_json_returns_empty_list(client, updates_file):
    """The exact failure seen in production — a truncated/invalid file."""
    updates_file.write_text('[{"date": "2026-08-05", "title": ', encoding="utf-8")
    res = client.get("/api/v1/updates")
    assert res.status_code == 200
    assert res.json() == []


def test_non_list_json_returns_empty_list(client, updates_file):
    """Valid JSON of the wrong shape must not reach the frontend, which expects an array."""
    updates_file.write_text('{"date": "2026-08-05"}', encoding="utf-8")
    res = client.get("/api/v1/updates")
    assert res.status_code == 200
    assert res.json() == []


def test_empty_file_returns_empty_list(client, updates_file):
    updates_file.write_text("", encoding="utf-8")
    res = client.get("/api/v1/updates")
    assert res.status_code == 200
    assert res.json() == []


def test_directory_instead_of_file_returns_empty_list(client, monkeypatch, tmp_path):
    """A path that exists but is not a readable file raises OSError, not JSONDecodeError."""
    monkeypatch.setattr(updates, "UPDATES_FILE", tmp_path)
    res = client.get("/api/v1/updates")
    assert res.status_code == 200
    assert res.json() == []
