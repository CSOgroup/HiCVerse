"""Interactive query jobs: compare_groups and the promoter heatmap through the 'interactive' queue.

The API and the worker must run the same code (services/heavy_queries) and share one cache
entry; job=1 answers 202 with a job id unless the result is cached; the jobs router reports
status, serves the result from the cache, and surfaces request errors with their status code.
"""
import json

import polars as pl
import pytest
from fastapi import HTTPException

import core.jobs as query_jobs
import routers.jobs as jobs_router
import routers.promoters as promoters_router
import routers.regions as regions_router
import services.heavy_queries as hq
import tasks

BASE = {"chrom": "chr1", "start": 1_000_000, "end": 1_200_000, "resolution": "100kbp",
        "AtlasCellLineage_A": "blood", "AtlasCellLineage_B": "cervix"}


def _fake_aggregate(chrom, start, end, samples, resolution, value_col):
    df = pl.DataFrame({"BinID1": [10], "BinID2": [11], "chrom1": [chrom], "start1": [start],
                       "end1": [start + 100_000], "chrom2": [chrom], "start2": [start + 100_000],
                       "end2": [start + 200_000], "dist": [1], "median": [float(len(samples))],
                       "log2_median": [0.0], "n_contacts": [len(samples)], "n_samples": [len(samples)]})
    return df, {"n_requested": len(samples), "n_unbalanced": 0, "n_group": len(samples)}


@pytest.fixture
def fake_region(monkeypatch):
    monkeypatch.setattr(hq, "aggregate_region_contacts", _fake_aggregate)


def test_direct_call_and_job_function_give_the_same_answer(client, fake_region):
    r = client.get("/api/v1/regions/compare_groups", params=BASE)
    assert r.status_code == 200, r.text
    p = {"chrom": "chr1", "start": 1_000_000, "end": 1_200_000, "resolution": "100kbp", "value_col": "oe",
         "A": {**dict.fromkeys(hq.GROUP_FIELDS), "AtlasCellLineage": "blood"},
         "B": {**dict.fromkeys(hq.GROUP_FIELDS), "AtlasCellLineage": "cervix"},
         "min_cis_contacts": None}
    assert json.loads(json.dumps(hq.compare_groups(p), default=str)) == r.json()
    assert r.json()["group_a"]["label"] == "blood" and r.json()["group_a"]["n_samples"] == 1


def test_job_mode_returns_a_job_id(client, fake_region, monkeypatch):
    sent = []
    monkeypatch.setattr(query_jobs, "jobs_available", lambda: True)

    async def miss(key):
        return None
    monkeypatch.setattr(regions_router, "cache_get", miss)
    monkeypatch.setattr(query_jobs, "submit", lambda name, p, key: sent.append((name, p, key)) or "job-1")
    r = client.get("/api/v1/regions/compare_groups", params={**BASE, "job": "true"})
    assert r.status_code == 202 and r.json()["job_id"] == "job-1"
    assert r.json()["result_url"] == "/api/v1/jobs/job-1/result"
    name, p, key = sent[0]
    assert name == "compare_groups" and p["A"]["AtlasCellLineage"] == "blood" and key.startswith("hv:cache:")


def test_job_mode_answers_a_cached_result_directly(client, monkeypatch):
    monkeypatch.setattr(query_jobs, "jobs_available", lambda: True)

    cached = {"gene_id": "GENE1", "filters": {}, "n_samples": 0, "max_bin_distance": 50, "data": []}

    async def hit(key):
        return cached
    monkeypatch.setattr(promoters_router, "cache_get", hit)
    monkeypatch.setattr(query_jobs, "submit", lambda *a: pytest.fail("must not submit on a cache hit"))
    r = client.get("/api/v1/promoters/query_promoter_heatmap", params={"gene_id": "GENE1", "job": "true"})
    assert r.status_code == 200 and r.json()["gene_id"] == "GENE1" and r.json()["data"] == []


def test_without_cache_job_mode_falls_back_to_a_direct_answer(client, fake_region, monkeypatch):
    monkeypatch.setattr(query_jobs, "jobs_available", lambda: False)
    monkeypatch.setattr(query_jobs, "submit", lambda *a: pytest.fail("no jobs without the cache"))
    r = client.get("/api/v1/regions/compare_groups", params={**BASE, "job": "true"})
    assert r.status_code == 200 and "group_a" in r.json()


class _Task:
    def __init__(self, status, result=None):
        self.status, self.result = status, result


@pytest.mark.parametrize("status,result,expect", [
    ("PENDING", None, "queued"), ("STARTED", None, "running"), ("REVOKED", None, "cancelled"),
    ("SUCCESS", {"ok": True, "cache_key": "k"}, "done"),
    ("SUCCESS", {"ok": False, "status_code": 404, "detail": "Group A matched no samples"}, "failed"),
    ("FAILURE", None, "failed"),
])
def test_job_status(client, monkeypatch, status, result, expect):
    monkeypatch.setattr(jobs_router, "AsyncResult", lambda job_id, app: _Task(status, result))
    body = client.get("/api/v1/jobs/j1").json()
    assert body["status"] == expect
    if result and not result.get("ok"):
        assert body["status_code"] == 404 and "Group A" in body["detail"]


def test_job_result_comes_from_the_cache_and_errors_keep_their_code(client, monkeypatch):
    async def get(key):
        return {"from": key}
    monkeypatch.setattr(jobs_router, "_get", get)
    monkeypatch.setattr(jobs_router, "AsyncResult", lambda job_id, app: _Task("SUCCESS", {"ok": True, "cache_key": "k1"}))
    assert client.get("/api/v1/jobs/j1/result").json() == {"from": "k1"}

    monkeypatch.setattr(jobs_router, "AsyncResult",
                        lambda job_id, app: _Task("SUCCESS", {"ok": False, "status_code": 400, "detail": "too large"}))
    r = client.get("/api/v1/jobs/j1/result")
    assert r.status_code == 400 and r.json()["detail"] == "too large"

    monkeypatch.setattr(jobs_router, "AsyncResult", lambda job_id, app: _Task("STARTED"))
    assert client.get("/api/v1/jobs/j1/result").status_code == 409

    async def gone(key):
        return None
    monkeypatch.setattr(jobs_router, "_get", gone)
    monkeypatch.setattr(jobs_router, "AsyncResult", lambda job_id, app: _Task("SUCCESS", {"ok": True, "cache_key": "k1"}))
    assert client.get("/api/v1/jobs/j1/result").status_code == 410


def test_cancel_terminates_the_task(client, monkeypatch):
    calls = []
    monkeypatch.setattr(jobs_router.celery_app.control, "revoke", lambda *a, **kw: calls.append((a, kw)))
    assert client.delete("/api/v1/jobs/j9").json()["status"] == "cancelled"
    assert calls == [(("j9",), {"terminate": True, "signal": "SIGTERM"})]


def test_task_writes_the_result_to_the_cache_under_the_endpoint_key(monkeypatch):
    stored = {}

    class FakeRedis:
        def set(self, key, value, ex):
            stored[key] = (json.loads(value), ex)

    import redis
    monkeypatch.setattr(redis.Redis, "from_url", staticmethod(lambda *a, **kw: FakeRedis()))
    monkeypatch.setitem(hq.JOBS, "compare_groups", lambda p: {"answer": p["x"]})
    out = tasks.query_job_task.run("compare_groups", {"x": 7}, "hv:cache:test")
    assert out == {"ok": True, "cache_key": "hv:cache:test"}
    assert stored["hv:cache:test"] == ({"answer": 7}, query_jobs.RESULT_TTL_S)


def test_task_reports_request_errors_with_their_code(monkeypatch):
    def boom(p):
        raise HTTPException(404, "No samples found for selected metadata filters")
    monkeypatch.setitem(hq.JOBS, "promoter_heatmap", boom)
    out = tasks.query_job_task.run("promoter_heatmap", {}, "k")
    assert out == {"ok": False, "status_code": 404, "detail": "No samples found for selected metadata filters"}
    assert tasks.query_job_task.run("nope", {}, "k")["status_code"] == 400
