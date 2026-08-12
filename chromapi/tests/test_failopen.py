"""The rate limiter and response cache must fail *open* when Redis is unavailable.

This is the one branch of the API guard that cannot be exercised by hand from outside the
stack: proving it live means stopping the redis-cache container, and the container ports are
not published to the host. The contract is important enough to be worth asserting rather
than assuming — it is the difference between a cache outage degrading gracefully and taking
the whole API down, since every gated read endpoint calls through the limiter.

Both modules already document the intent (`core/ratelimit.py`: "Fail-open: any Redis error
returns 'allowed' so the limiter can never take the API down"; `core/redis_client.py`:
"Callers must treat every operation as best-effort and fail open on error"). These tests
hold them to it.

Async functions are driven with asyncio.run rather than pytest-asyncio, which is not in
requirements-dev.txt and is not worth adding for three tests.
"""
import asyncio

import core.cache as cache_mod
import core.ratelimit as rl


class _BoomRedis:
    """Stand-in for a Redis client that is down: every operation raises."""

    async def incr(self, *a, **kw):
        raise ConnectionError("redis-cache is down")

    async def expire(self, *a, **kw):
        raise ConnectionError("redis-cache is down")

    async def get(self, *a, **kw):
        raise ConnectionError("redis-cache is down")

    async def set(self, *a, **kw):
        raise ConnectionError("redis-cache is down")


class _CountingRedis:
    """Minimal working stand-in: INCR against an in-process dict."""

    def __init__(self):
        self.store: dict[str, int] = {}
        self.expiries: list[tuple[str, int]] = []

    async def incr(self, key):
        self.store[key] = self.store.get(key, 0) + 1
        return self.store[key]

    async def expire(self, key, ttl):
        self.expiries.append((key, ttl))


def test_ratelimit_allows_when_redis_is_down(monkeypatch):
    """A dead cache must not turn every gated request into a 429 or a 500."""
    monkeypatch.setattr(rl, "get_cache_redis", lambda: _BoomRedis())

    # Far more calls than the limit — every one should still be allowed.
    results = [
        asyncio.run(rl.allow("someone", limit=1, window=60, scope="read"))
        for _ in range(5)
    ]
    assert all(results), "limiter must fail open when Redis raises"


def test_ratelimit_enforces_the_limit_when_redis_works(monkeypatch):
    """The counterpart: with a working client the limit is actually applied.

    Without this, the fail-open test above could pass against a limiter that simply always
    returns True.
    """
    fake = _CountingRedis()
    monkeypatch.setattr(rl, "get_cache_redis", lambda: fake)

    verdicts = [
        asyncio.run(rl.allow("alice", limit=3, window=60, scope="read"))
        for _ in range(5)
    ]
    assert verdicts == [True, True, True, False, False]

    # TTL is set once, on the first hit of the window, not on every increment.
    assert len(fake.expiries) == 1
    assert fake.expiries[0][1] == 61  # window + 1, so the counter is readable to the edge


def test_ratelimit_treats_a_non_positive_limit_as_unlimited(monkeypatch):
    """limit <= 0 short-circuits before touching Redis at all."""
    def _boom():
        raise AssertionError("Redis must not be consulted when the limit is <= 0")

    monkeypatch.setattr(rl, "get_cache_redis", _boom)
    assert asyncio.run(rl.allow("bob", limit=0, window=60, scope="read")) is True


def test_cache_still_computes_when_redis_is_down(monkeypatch):
    """A dead cache degrades to 'always miss', never to an error.

    CACHE_ENABLED is read from config at import, and CI runs with it false, so it is forced
    on here — otherwise the cache path under test would be skipped entirely.
    """
    monkeypatch.setattr(cache_mod, "CACHE_ENABLED", True)
    monkeypatch.setattr(cache_mod, "get_cache_redis", lambda: _BoomRedis())

    calls = []

    def compute():
        calls.append(1)
        return {"value": 42}

    result = asyncio.run(cache_mod.cached_json("hv:cache:v1:test:abc", compute, ttl=60))

    assert result == {"value": 42}, "the computed value must still be returned"
    assert len(calls) == 1, "compute must run exactly once on a failed lookup"


def test_make_key_is_order_independent():
    """Cache keys canonicalise their params, so argument order cannot split the cache."""
    a = cache_mod.make_key("region", {"chrom": "chr1", "start": 1, "end": 2})
    b = cache_mod.make_key("region", {"end": 2, "start": 1, "chrom": "chr1"})
    assert a == b
    assert a != cache_mod.make_key("region", {"chrom": "chr2", "start": 1, "end": 2})
