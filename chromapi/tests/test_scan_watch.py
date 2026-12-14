"""Scan watch: a client covering half a chromosome is flagged once; nothing ever breaks a request."""
import asyncio

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import core.scan_watch as sw


class FakePipe:
    def __init__(self, r):
        self.r, self.ops = r, []

    def setbit(self, k, i, v):
        self.ops.append(("setbit", k, i, v)); return self

    def expire(self, k, s):
        self.ops.append(("expire", k, s)); return self

    def bitcount(self, k):
        self.ops.append(("bitcount", k)); return self

    def incrby(self, k, n):
        self.ops.append(("incrby", k, n)); return self

    async def execute(self):
        out = []
        for op in self.ops:
            out.append(getattr(self.r, "_" + op[0])(*op[1:]))
        return out


class FakeRedis:
    def __init__(self):
        self.bits, self.ints, self.flags = {}, {}, set()

    def pipeline(self):
        return FakePipe(self)

    def _setbit(self, k, i, v):
        s = self.bits.setdefault(k, set()); old = int(i in s); s.add(i); return old

    def _expire(self, k, s):
        return True

    def _bitcount(self, k):
        return len(self.bits.get(k, ()))

    def _incrby(self, k, n):
        self.ints[k] = self.ints.get(k, 0) + n; return self.ints[k]

    async def set(self, k, v, nx=False, ex=None):
        if nx and k in self.flags:
            return None
        self.flags.add(k); return True


def run(coro):
    return asyncio.get_event_loop().run_until_complete(coro) if False else asyncio.run(coro)


def test_windows_cover_the_request_and_clip_to_the_chromosome():
    assert list(sw.windows("chr8", 0, 1_000_000)) == [0]
    assert list(sw.windows("chr8", 999_999, 1_000_001)) == [0, 1]
    assert len(sw.windows("chr21", None, None)) == sw.n_windows("chr21") == 47
    assert list(sw.windows("chr21", 46_000_000, 10**12)) == [46]
    assert list(sw.windows("chr21", 5_000_000, 5_000_000)) == []


def test_half_a_chromosome_is_flagged_once(monkeypatch):
    monkeypatch.setattr(sw, "SCAN_WATCH_CHROM_FRACTION", 0.5)
    monkeypatch.setattr(sw, "SCAN_WATCH_GENOME_MB", 10_000)
    r = FakeRedis()
    n = sw.n_windows("chr21")                          # 47 windows
    flags = []
    for s in range(0, 30_000_000, 2_000_000):          # 15 requests of 2 Mb = 30 windows
        flags += run(sw.record("1.2.3.4", "contacts", "chr21", sw.windows("chr21", s, s + 2_000_000), redis=r))
    assert [f["scope"] for f in flags] == ["chromosome"]  # crossed 50% once, flagged once
    assert flags[0]["target"] == "chr21" and flags[0]["value"] >= 0.5
    assert r._bitcount("hv:scan:1.2.3.4:contacts:chr21") == 30 < n


def test_a_normal_session_of_scattered_loci_is_not_flagged(monkeypatch):
    monkeypatch.setattr(sw, "SCAN_WATCH_CHROM_FRACTION", 0.5)
    r = FakeRedis()
    flags = []
    for s in (49_850_000, 127_200_000, 102_040_000, 26_500_000, 49_850_000):   # a browsing session
        flags += run(sw.record("5.6.7.8", "contacts", "chr7", sw.windows("chr7", s, s + 1_000_000), redis=r))
    assert flags == []


def test_repeated_windows_do_not_add_to_the_genome_total(monkeypatch):
    monkeypatch.setattr(sw, "SCAN_WATCH_GENOME_MB", 5)
    monkeypatch.setattr(sw, "SCAN_WATCH_CHROM_FRACTION", 2.0)  # chromosome flag off
    r = FakeRedis()
    for _ in range(10):
        assert run(sw.record("c", "contacts", "chr1", sw.windows("chr1", 0, 3_000_000), redis=r)) == []
    flags = run(sw.record("c", "contacts", "chr2", sw.windows("chr2", 0, 2_000_000), redis=r))
    assert [f["scope"] for f in flags] == ["genome"] and flags[0]["value"] == 5


def _app(monkeypatch, redis):
    app = FastAPI()
    app.middleware("http")(sw.scan_watch_middleware)

    @app.get("/api/v1/regions/regionSlice")
    def slice_(chrom: str, start: int, end: int):
        return {"ok": True}

    @app.get("/api/v1/annotations/genes")
    def genes(chrom: str, start: int, end: int):
        return {"ok": True}

    monkeypatch.setattr(sw, "get_cache_redis", lambda: redis)
    monkeypatch.setattr(sw, "SCAN_WATCH_ENABLED", True)
    return TestClient(app)


def test_middleware_flags_a_whole_chromosome_walk_and_sets_the_gauge(monkeypatch):
    monkeypatch.setattr(sw, "SCAN_WATCH_CHROM_FRACTION", 0.5)
    c = _app(monkeypatch, FakeRedis())
    hdr = {"X-Forwarded-For": "9.9.9.9", "User-Agent": "python-requests/2.32"}
    for s in range(0, 46_000_000, 10_000_000):
        assert c.get(f"/api/v1/regions/regionSlice?chrom=chr21&start={s}&end={s + 10_000_000}", headers=hdr).status_code == 200
    v = sw.scan_coverage.labels("9.9.9.9", "chromosome", "chr21", "contacts")._value.get()
    assert v >= 0.5


def test_old_flagged_series_are_dropped_by_the_expiry(monkeypatch):
    monkeypatch.setattr(sw, "SCAN_WATCH_KEEP_S", 100)
    labels = ("7.7.7.7", "chromosome", "chr22", "contacts")
    sw.scan_coverage.labels(*labels).set(0.6)
    sw._gauge_set_at[labels] = 1000.0
    sw._expire_old_series(1050.0)
    assert labels in sw._gauge_set_at                        # 50 s old: kept
    sw._expire_old_series(1101.0)
    assert labels not in sw._gauge_set_at                    # 101 s old: dropped
    assert all(s.labels.get("client") != "7.7.7.7"
               for m in sw.scan_coverage.collect() for s in m.samples)


def test_unwatched_paths_are_ignored(monkeypatch):
    r = FakeRedis()
    c = _app(monkeypatch, r)
    c.get("/api/v1/annotations/genes?chrom=chr21&start=0&end=46000000")
    assert r.bits == {}


def test_a_redis_failure_never_breaks_the_request(monkeypatch):
    class Broken:
        def pipeline(self):
            raise ConnectionError("redis down")
    c = _app(monkeypatch, Broken())
    resp = c.get("/api/v1/regions/regionSlice?chrom=chr8&start=0&end=10000000")
    assert resp.status_code == 200 and resp.json() == {"ok": True}
