"""The same checks for both storages. The Postgres half needs RADAR_TEST_DB_URI and uses a throwaway schema."""
import os
import uuid

import psycopg
import pytest

from radar import storage as st
from radar.util import redact


@pytest.fixture(scope="module")
def postgres():
    uri = os.environ.get("RADAR_TEST_DB_URI")
    if not uri:
        pytest.skip("RADAR_TEST_DB_URI is not set")
    schema = f"radar_test_{uuid.uuid4().hex[:10]}"
    s = st.PostgresStorage(uri, schema)
    yield s
    s._run(lambda cur: cur.execute(f"drop schema {schema} cascade"))
    s.close()


@pytest.fixture(params=["json", "postgres"])
def storage(request, tmp_path):
    if request.param == "json":
        return st.JsonStorage(tmp_path / "data", tmp_path / "cache")
    s = request.getfixturevalue("postgres")
    s._loaded.clear()
    s._run(lambda cur: cur.execute("truncate " + ", ".join(f"{s._schema}.{t}" for t in ("jobs", "companies", "descriptions", "documents", "snapshots", "trend_runs"))))
    return s


def record(n, closed=None, years=None):
    return {"id": f"c:{n}", "title": f"FPGA Engineer {n} — 東京", "company": "C", "track": "FPGA/RTL", "min_years": years, "skills": ["C++"], "closed_at": closed}


def test_company_round_trip_update_and_delete(storage):
    assert storage.load_company("c") == {} or storage.load_company("c") == {"jobs": {}}
    storage.save_company("c", {"jobs": {"1": record(1), "2": record(2, years=0)}, "skipped": ["9"], "skipped_version": "v"})
    got = storage.load_company("c")
    assert got["jobs"]["2"]["min_years"] == 0 and got["skipped"] == ["9"]
    got["jobs"]["1"]["title"] = "Changed"
    del got["jobs"]["2"]
    storage.save_company("c", got)
    again = storage.load_company("c")
    assert list(again["jobs"]) == ["1"] and again["jobs"]["1"]["title"] == "Changed"
    assert storage.company_ids() == ["c"]


def test_open_jobs_leaves_out_closed_ones(storage):
    storage.save_company("c", {"jobs": {"1": record(1), "2": record(2, closed="2026-12-01T00:00:00Z")}, "skipped": []})
    assert [j["id"] for j in storage.open_jobs()] == ["c:1"]


def test_documents_snapshots_and_descriptions(storage):
    assert storage.load_doc("state") == {}
    storage.save_doc("state", {"n": 1})
    storage.save_doc("state", {"n": 2})
    assert storage.load_doc("state") == {"n": 2}
    for day in ("2026-12-02", "2026-12-01", "2026-12-03"):
        storage.save_snapshot(day, {"day": day})
    assert storage.snapshot_days() == ["2026-12-01", "2026-12-02", "2026-12-03"]
    assert [s["day"] for s in storage.load_snapshots(["2026-12-01", "2026-12-03"])] == ["2026-12-01", "2026-12-03"]
    storage.save_descriptions("c", {"1": {"description": "a"}, "2": {"description": "b"}})
    storage.save_descriptions("c", {"2": {"description": "b2"}})
    assert storage.load_descriptions("c") == {"2": {"description": "b2"}}


def test_copy_all(storage, tmp_path):
    source = st.JsonStorage(tmp_path / "old", tmp_path / "old_cache")
    source.save_company("c", {"jobs": {"1": record(1)}, "skipped": []})
    source.save_doc("jsearch_usage", {"requests_by_day": {"2026-12-24": 2}})
    source.save_snapshot("2026-12-24", {"day": "2026-12-24"})
    assert st.copy_all(source, storage) == (1, 1, 1)
    assert storage.load_doc("jsearch_usage")["requests_by_day"] == {"2026-12-24": 2}
    assert storage.open_jobs()[0]["title"] == record(1)["title"]


def test_an_unreachable_database_gives_a_clear_error_without_the_address(monkeypatch):
    def refuse(*a, **k):
        raise psycopg.OperationalError("connection to server at secret-host.example, user made-up-user failed")
    monkeypatch.setattr(psycopg, "connect", refuse)
    with pytest.raises(st.StorageError) as err:
        st.PostgresStorage("postgres://u:pw@secret-host.example/db", sleep=lambda s: None)
    assert "secret-host" not in str(err.value) and "Layerbase" in str(err.value)
    assert "pw" not in redact("failed: postgres://u:pw@secret-host.example:123/db?sslmode=require")


def test_reconnects_once_after_a_lost_connection(storage):
    if storage.name != "Postgres":
        pytest.skip("Postgres only")
    storage._conn.close()
    storage.save_doc("state", {"n": 3})
    assert storage.load_doc("state") == {"n": 3}


def test_closed_jobs_and_runs(storage):
    storage.save_company("c", {"jobs": {"1": record(1), "2": record(2, closed="2026-12-01T00:00:00Z"), "3": record(3, closed="2026-11-01T00:00:00Z")}})
    assert [j["id"] for j in storage.closed_jobs("2026-11-15T00:00:00Z")] == ["c:2"]
    for at in ("2026-12-24T06:00:00Z", "2026-12-24T00:00:00Z", "2026-12-24T12:00:00Z"):
        storage.save_run(at, {"at": at})
    assert [r["at"][11:13] for r in storage.load_runs(2)] == ["06", "12"]


def test_an_older_database_gets_the_new_columns(postgres):
    postgres._loaded.clear()
    postgres._run(lambda cur: cur.execute("; ".join(f"alter table {postgres._schema}.jobs drop column {c}" for c in ("work_mode", "salary_min", "investor_tags", "company_type"))), write=False)
    postgres.save_company("old", {"jobs": {"1": record(1), "2": {**record(2), "work_mode": "Remote", "salary_min": 80.5, "investor_tags": ["a16z"], "company_type": "Startup / VC-Backed"}}})
    again = st.PostgresStorage(os.environ["RADAR_TEST_DB_URI"], postgres._schema)
    rows = again._query("select ext_id, work_mode, salary_min::float, investor_tags, company_type from {s}.jobs where company_id = 'old' order by 1")
    again.close()
    assert rows == [("1", None, None, None, None), ("2", "Remote", 80.5, ["a16z"], "Startup / VC-Backed")]


def test_only_one_run_holds_the_lease(storage):
    assert storage.take_lease("a", "2026-12-01T00:00:00Z", "2026-12-01T00:15:00Z")
    assert not storage.take_lease("b", "2026-12-01T00:10:00Z", "2026-12-01T00:25:00Z")
    assert storage.take_lease("a", "2026-12-01T00:10:00Z", "2026-12-01T00:25:00Z")  # renewed
    storage.end_lease("b")  # not the holder
    assert not storage.take_lease("b", "2026-12-01T00:20:00Z", "2026-12-01T00:35:00Z")
    assert storage.take_lease("b", "2026-12-01T00:26:00Z", "2026-12-01T00:41:00Z")
    storage.end_lease("b")
    assert storage.take_lease("c", "2026-12-01T00:27:00Z", "2026-12-01T00:42:00Z")
