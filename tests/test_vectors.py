import json

import pytest
import requests

from radar import vectors


class MemoryStorage:
    def __init__(self, docs=None):
        self.docs = dict(docs or {})
        self.saves = 0

    def load_doc(self, name):
        return json.loads(json.dumps(self.docs.get(name, {})))

    def save_doc(self, name, value):
        self.docs[name] = json.loads(json.dumps(value))
        self.saves += 1


class FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload if payload is not None else {"success": True}

    def json(self):
        return self._payload


def make_job(idx, *, for_me=False, score=50, title="FPGA Engineer", company="Acme", excerpt="RTL Verilog Vivado"):
    return {
        "id": f"greenhouse-acme:{idx}",
        "title": f"{title} {idx}",
        "company": company,
        "track": "FPGA/RTL",
        "level": "Entry",
        "work_mode": "On-site",
        "city": "Singapore",
        "country": "Singapore",
        "skills": ["Verilog", "FPGA", "SystemVerilog"],
        "summary": "Build low-latency FPGA pipelines.",
        "excerpt": excerpt,
        "for_me": for_me,
        "score": score,
    }


def make_cloudflare_stub():
    calls = {"embed": [], "upsert": [], "delete": []}

    def post(url, headers=None, json=None, data=None, timeout=None):
        if "/ai/run/" in url:
            texts = json["text"]
            calls["embed"].append(list(texts))
            return FakeResponse(200, {"success": True, "result": {"data": [[0.01] * vectors.DIMENSIONS for _ in texts]}})
        if "/vectorize/v2/indexes/" in url and url.endswith("/upsert"):
            rows = [line for line in data.decode("utf-8").splitlines() if line.strip()]
            calls["upsert"].append([__import__("json").loads(r)["id"] for r in rows])
            return FakeResponse(200, {"success": True, "result": {"mutationId": "m1"}})
        if "/vectorize/v2/indexes/" in url and url.endswith("/delete_by_ids"):
            calls["delete"].append(list(json["ids"]))
            return FakeResponse(200, {"success": True, "result": {"mutationId": "m2"}})
        raise AssertionError(f"Unexpected URL: {url}")

    return calls, post


@pytest.fixture
def cf_env(monkeypatch):
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "acct-test-123")
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "super-secret-cf-token-xyz")


def test_vector_id_keeps_short_ids_and_hashes_long_ids_under_64_bytes():
    short_id = "greenhouse-tenstorrent:5316738007"
    assert vectors.vector_id(short_id) == short_id
    exact_64 = "a" * 64
    assert vectors.vector_id(exact_64) == exact_64
    long_ashby = "ashby-airspace-intelligence.com:a035a6a4-0aee-4611-ae43-d0592995416a"
    hashed = vectors.vector_id(long_ashby)
    assert hashed == "~f6ca14d14d9260c643917a2617201bb1"
    assert len(hashed.encode("utf-8")) == 33
    assert hashed != vectors.vector_id(long_ashby + "x")


def test_delta_sync_skips_unchanged_embeds_changed_and_deletes_closed(cf_env):
    storage = MemoryStorage()
    calls, post = make_cloudflare_stub()
    jobs = [make_job(1, for_me=True, score=90), make_job(2, for_me=False, score=60)]

    # First run embeds both jobs.
    first = vectors.sync_vectors(storage, jobs, post=post, log=lambda *_: None)
    assert first["status"] == "ok"
    assert first["upserted"] == 2 and first["deleted"] == 0 and first["indexed"] == 2
    assert len(calls["embed"]) == 1 and len(calls["upsert"]) == 1 and calls["delete"] == []

    # Second run with identical jobs makes zero API calls and spends 0 Neurons.
    second = vectors.sync_vectors(storage, jobs, post=post, log=lambda *_: None)
    assert second["status"] == "ok"
    assert second["upserted"] == 0 and second["deleted"] == 0 and second["neurons"] == 0
    assert len(calls["embed"]) == 1 and len(calls["upsert"]) == 1 and calls["delete"] == []

    # Third run: job 1 edited, job 2 closed, job 3 added.
    edited = make_job(1, for_me=True, score=90, excerpt="Updated Vivado and HLS responsibilities")
    added = make_job(3, for_me=True, score=85)
    third = vectors.sync_vectors(storage, [edited, added], post=post, log=lambda *_: None)
    assert third["status"] == "ok"
    assert third["upserted"] == 2 and third["deleted"] == 1 and third["indexed"] == 2
    assert calls["delete"] == [["greenhouse-acme:2"]]
    assert sorted(calls["upsert"][-1]) == ["greenhouse-acme:1", "greenhouse-acme:3"]


def test_priority_selection_enforces_hard_10k_cap_and_deletes_dropped_jobs(cf_env):
    storage = MemoryStorage()
    calls, post = make_cloudflare_stub()
    # 5 for_me jobs and 10,010 non-for_me jobs -> strictly 10,000 selected, with all 5 for_me first.
    all_jobs = [make_job(i, for_me=(i < 5), score=100 - (i % 50)) for i in range(10_015)]
    selected = vectors.select_priority_jobs(all_jobs)
    assert len(selected) == vectors.MAX_INDEXED_JOBS == 10_000
    assert all(j["for_me"] for j in selected[:5])

    # Pre-seed storage with a job that fell out of the capped selection and confirm it gets deleted.
    kept = [make_job(1, for_me=True, score=95), make_job(2, for_me=False, score=80)]
    storage.save_doc(
        vectors.STATE_DOC,
        {
            "version": vectors.STATE_VERSION,
            "model": vectors.MODEL,
            "index": vectors.INDEX_NAME,
            "items": {
                "greenhouse-acme:1": vectors.content_hash(vectors.build_text(kept[0])),
                "greenhouse-acme:dropped": "deadbeef12345678",
            },
        },
    )
    res = vectors.sync_vectors(storage, kept, max_jobs=2, post=post, log=lambda *_: None)
    assert res["status"] == "ok"
    assert res["deleted"] == 1 and res["upserted"] == 1
    assert calls["delete"] == [["greenhouse-acme:dropped"]]
    assert calls["upsert"] == [["greenhouse-acme:2"]]


def test_per_run_neuron_cap_stops_cleanly_and_persists_partial_progress(cf_env):
    storage = MemoryStorage()
    calls, post = make_cloudflare_stub()
    # Each job text is ~600 chars -> ~200 est tokens -> ~0.4 est Neurons.
    jobs = [make_job(i, for_me=True, excerpt="FPGA RTL Verilog SystemVerilog " * 20) for i in range(20)]
    single_cost = vectors.estimate_neurons([vectors.build_text(jobs[0])])
    # Allow enough budget for roughly 3 jobs only.
    budget = single_cost * 3.2
    first = vectors.sync_vectors(storage, jobs, max_neurons=budget, post=post, log=lambda *_: None)
    assert first["status"] == "ok"
    assert first["upserted"] == 3
    assert first["neurons"] <= budget
    assert first["remaining"] == 17
    assert len(storage.load_doc(vectors.STATE_DOC)["items"]) == 3

    # Next run resumes with the next 3 jobs without re-embedding the first 3.
    second = vectors.sync_vectors(storage, jobs, max_neurons=budget, post=post, log=lambda *_: None)
    assert second["status"] == "ok"
    assert second["upserted"] == 3
    assert second["indexed"] == 6
    assert set(calls["upsert"][0]).isdisjoint(set(calls["upsert"][1]))


def test_max_upserts_limit_does_not_delete_other_open_jobs(cf_env):
    storage = MemoryStorage()
    calls, post = make_cloudflare_stub()
    jobs = [make_job(i, for_me=True) for i in range(10)]
    first = vectors.sync_vectors(storage, jobs, max_upserts=3, post=post, log=lambda *_: None)
    assert first["status"] == "ok"
    assert first["upserted"] == 3 and first["remaining"] == 7 and calls["delete"] == []

    second = vectors.sync_vectors(storage, jobs, max_upserts=3, post=post, log=lambda *_: None)
    assert second["status"] == "ok"
    assert second["upserted"] == 3 and second["indexed"] == 6 and calls["delete"] == []


@pytest.mark.parametrize("error_mode", [403, 429, 503, "network"])
def test_ci_non_fatal_on_http_and_network_errors_with_redacted_logs(cf_env, error_mode):
    storage = MemoryStorage()
    logs = []
    jobs = [make_job(1, for_me=True)]

    def failing_post(url, **kwargs):
        if error_mode == "network":
            raise requests.ConnectionError("broken link with super-secret-cf-token-xyz")
        return FakeResponse(
            error_mode,
            {"success": False, "errors": [{"message": f"failed ({error_mode}) token=super-secret-cf-token-xyz"}]},
        )

    res = vectors.sync_vectors(storage, jobs, post=failing_post, log=logs.append)
    assert res["status"] == "failed"
    assert len(logs) == 1
    assert "super-secret-cf-token-xyz" not in logs[0]
    assert "super-secret-cf-token-xyz" not in res["note"]


def test_skips_cleanly_when_credentials_unset(monkeypatch):
    monkeypatch.delenv("CLOUDFLARE_ACCOUNT_ID", raising=False)
    monkeypatch.delenv("CLOUDFLARE_API_TOKEN", raising=False)
    storage = MemoryStorage()
    res = vectors.sync_vectors(storage, [make_job(1)], log=lambda *_: None)
    assert res["status"] == "skipped"
