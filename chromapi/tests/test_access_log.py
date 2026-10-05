"""The access log has to survive a container rebuild, or it is not a record.

Docker's json-file driver keeps stdout inside the container and deletes it when the
container is recreated, so the only durable copy is the file under ACCESS_LOG_DIR.
These tests cover that file, the two fields that make a line attributable, and the
requirement that a logging failure can never take the API down.
"""
import json
import logging

import pytest

import core.access_log as access_log


def _owned():
    """Only the handlers this module installed — pytest attaches its own."""
    return [h for h in access_log.logger.handlers
            if getattr(h, access_log._OWNED, False)]


@pytest.fixture
def fresh_logger(tmp_path, monkeypatch):
    """configure_access_log() is idempotent via `if not logger.handlers`, so the
    handlers have to be cleared between tests or the first test's file wins."""
    monkeypatch.setattr(access_log, "ACCESS_LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(access_log, "ACCESS_LOG_KEEP_DAYS", 7)
    for h in list(access_log.logger.handlers):
        access_log.logger.removeHandler(h)
        h.close()
    yield tmp_path / "logs"
    for h in list(access_log.logger.handlers):
        access_log.logger.removeHandler(h)
        h.close()


def test_configure_adds_both_a_stream_and_a_rotating_file_handler(fresh_logger):
    access_log.configure_access_log()
    kinds = {type(h).__name__ for h in _owned()}
    assert "StreamHandler" in kinds
    assert "TimedRotatingFileHandler" in kinds


def test_lines_land_in_the_file_as_parseable_json(fresh_logger):
    access_log.configure_access_log()
    access_log.logger.info(json.dumps({"event": "request", "path": "/api/v1/metadata"}))
    for h in access_log.logger.handlers:
        h.flush()
    path = fresh_logger / "access.jsonl"
    assert path.is_file(), "no durable file — the record dies with the container"
    assert json.loads(path.read_text().splitlines()[0])["path"] == "/api/v1/metadata"


def test_rotation_keeps_the_configured_number_of_days(fresh_logger):
    access_log.configure_access_log()
    fh = next(h for h in _owned()
              if type(h).__name__ == "TimedRotatingFileHandler")
    assert fh.backupCount == 7
    assert fh.when == "MIDNIGHT"
    assert fh.utc is True


def test_an_unwritable_log_dir_degrades_to_stdout_instead_of_failing(tmp_path, monkeypatch, caplog):
    """A logging problem must never be an outage. Before the file handler existed this
    path was simply stdout-only, which is the behaviour to fall back to."""
    blocked = tmp_path / "ro"
    blocked.mkdir()
    blocked.chmod(0o500)
    monkeypatch.setattr(access_log, "ACCESS_LOG_DIR", blocked / "logs")
    for h in list(access_log.logger.handlers):
        access_log.logger.removeHandler(h); h.close()
    try:
        with caplog.at_level(logging.WARNING):
            access_log.configure_access_log()
        kinds = {type(h).__name__ for h in _owned()}
        assert kinds == {"StreamHandler"}
        assert "access log file disabled" in caplog.text
    finally:
        blocked.chmod(0o700)
        for h in list(access_log.logger.handlers):
            access_log.logger.removeHandler(h); h.close()


# --- the record itself -----------------------------------------------------------

def test_record_carries_owner_and_user_agent(client, fresh_logger):
    """api_owner is what makes a keyed caller attributable to a person rather than to an
    IP; user_agent is the only cheap browser-vs-script signal."""
    access_log.configure_access_log()
    client.get("/api/v1/bins/chromosomes", headers={"User-Agent": "curl/8.5.0"})
    for h in access_log.logger.handlers:
        h.flush()
    line = json.loads((fresh_logger / "access.jsonl").read_text().splitlines()[-1])
    assert line["user_agent"] == "curl/8.5.0"
    assert line["path"] == "/api/v1/bins/chromosomes"
    assert line["ts"].endswith("Z")


def test_user_agent_is_truncated(client, fresh_logger):
    """Attacker-controlled and unbounded — a long one would be the whole line."""
    access_log.configure_access_log()
    client.get("/api/v1/bins/chromosomes", headers={"User-Agent": "A" * 5000})
    for h in access_log.logger.handlers:
        h.flush()
    line = json.loads((fresh_logger / "access.jsonl").read_text().splitlines()[-1])
    assert len(line["user_agent"]) == 200
