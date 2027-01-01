"""Applications are read from another project's schema and may only end up in _site. All data here is made up."""
import itertools
import json
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import psycopg
import pytest
import requests

from radar import pipeline
from radar import storage as st
from radar.util import iso
from test_pipeline import NOW, days_later, raw, world  # noqa: F401 (world is a fixture)

SHA = "0123456789abcdef" * 4
URI = "postgres://made-up-user:made-up-pw@db.example.com/x"
FULL = {"id": 7, "company": "Example Chips", "role_title": "FPGA Engineer", "job_url": "https://jobs.example.com/7",
        "applied_at": datetime(2026, 12, 24, 1, 30, tzinfo=timezone(timedelta(hours=5, minutes=30))), "shodha_job_id": "greenhouse-good:1",
        "job_description": "  Line one\n\n<b>Line two</b> 東京\n", "pdf_sha256": SHA}
EMPTY = {**dict.fromkeys(FULL), "id": 9, "job_url": "https://jobs.example.com/9", "applied_at": datetime(2026, 12, 20, tzinfo=timezone.utc)}


class FakeCursor:
    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, args=()):
        assert self.conn.in_transaction
        self.conn.sent.append(sql)
        if sql.startswith("select") and self.conn.error:
            raise self.conn.error
        return self

    def fetchall(self):
        return self.conn.rows


class FakeConnection:
    closed = in_transaction = False

    def __init__(self, rows=(), error=None):
        self.rows, self.error, self.sent, self.transactions = list(rows), error, [], 0

    @contextmanager
    def transaction(self):
        self.transactions += 1
        self.in_transaction = True
        try:
            yield
        finally:
            self.in_transaction = False

    def cursor(self, **kw):
        return FakeCursor(self)


def database(conn, monkeypatch):
    """A PostgresStorage on a fake connection, without the start-up that creates our own tables."""
    monkeypatch.setattr(st.PostgresStorage, "_run", lambda self, work, write=True: None)
    storage = st.PostgresStorage(URI)
    storage._conn = conn
    return storage


def export(storage, root):
    out = root / "_site" / "data"
    pipeline.publish_applications(storage, out, NOW)
    return read(root)


def read(root):
    return json.loads((root / "_site" / "data" / "applications.json").read_text())


def files(root):
    return sorted(p.name for p in (root / "_site" / "data" / "applications").glob("*"))


def no_connection(monkeypatch):
    monkeypatch.setattr(psycopg, "connect", lambda *a, **k: pytest.fail("must not connect to a database"))


UNAVAILABLE = {"status": "unavailable", "generated_at": iso(NOW), "applications": []}


def test_full_null_and_missing_pdf_rows(tmp_path, monkeypatch):
    rows = [FULL, {**FULL, "id": 8, "pdf_sha256": None, "job_description": " \n "}, EMPTY]
    got = export(database(FakeConnection(rows), monkeypatch), tmp_path)
    common = {"company": "Example Chips", "role_title": "FPGA Engineer", "job_url": "https://jobs.example.com/7", "applied_at": "2026-12-23T20:00:00Z", "shodha_job_id": "greenhouse-good:1"}
    assert got == {"status": "ok", "generated_at": iso(NOW), "applications": [
        {"id": 7, **common, "has_description": True, "pdf_sha256": SHA},
        {"id": 8, **common, "has_description": False},
        {"id": 9, "company": None, "role_title": None, "job_url": "https://jobs.example.com/9", "applied_at": "2026-12-20T00:00:00Z", "shodha_job_id": None, "has_description": False}]}
    assert files(tmp_path) == ["7.json"]
    assert json.loads((tmp_path / "_site/data/applications/7.json").read_text()) == {"description": FULL["job_description"]}


@pytest.mark.parametrize("sha", [SHA.upper(), SHA[:-1], SHA + "\n", "../" + SHA])
def test_a_bad_hash_is_left_out(tmp_path, monkeypatch, sha):
    got = export(database(FakeConnection([{**FULL, "pdf_sha256": sha}]), monkeypatch), tmp_path)
    assert got["status"] == "ok" and "pdf_sha256" not in got["applications"][0]


def test_no_applications_is_not_unavailable(tmp_path, monkeypatch):
    assert export(database(FakeConnection(), monkeypatch), tmp_path) == {**UNAVAILABLE, "status": "ok"}


def test_the_query_only_reads(monkeypatch):
    conn = FakeConnection([FULL])
    assert database(conn, monkeypatch).applications() == [FULL]
    assert conn.transactions == 1 and conn.sent[0] == "set transaction read only"
    assert [s.split(" = ")[0] for s in conn.sent[1:3]] == ["set local statement_timeout", "set local idle_in_transaction_session_timeout"]
    assert len(conn.sent) == 4 and conn.sent[3].startswith("select ") and "left join autofill.pdf_blobs" in conn.sent[3]
    assert conn.sent[3].endswith("order by a.applied_at desc, a.id desc")
    assert "autofill" not in st.SCHEMA


@pytest.mark.parametrize("error", [psycopg.errors.UndefinedTable, psycopg.errors.QueryCanceled, psycopg.OperationalError])
def test_a_failed_query_gives_unavailable_and_logs_only_the_type(tmp_path, monkeypatch, capfd, error):
    conn = FakeConnection(error=error("SECRET at db.example.com"))
    assert export(database(conn, monkeypatch), tmp_path) == UNAVAILABLE
    printed = "".join(capfd.readouterr())
    assert printed == f"Applications are unavailable ({error.__name__}).\n"


def test_a_bad_row_leaves_nothing_behind(tmp_path, monkeypatch, capfd):
    rows = [FULL, {**FULL, "id": 8, "applied_at": "SECRET"}]
    assert export(database(FakeConnection(rows), monkeypatch), tmp_path) == UNAVAILABLE
    assert files(tmp_path) == [] and "SECRET" not in "".join(capfd.readouterr())


def test_a_failure_still_publishes_the_site(world, monkeypatch):
    def fail(self):
        raise psycopg.errors.UndefinedTable("x")
    monkeypatch.setattr(st.JsonStorage, "applications", fail)
    pipeline.run()
    assert read(world[1])["status"] == "unavailable"
    assert {"jobs-index.json", "jobs-0.json", "history.json", "health.json", "closed.json", "insights.json"} <= {p.name for p in (world[1] / "_site" / "data").iterdir()}


def test_without_a_database_nothing_connects(world, monkeypatch, capfd):
    no_connection(monkeypatch)
    pipeline.run()
    assert read(world[1]) == {**UNAVAILABLE, "generated_at": read(world[1])["generated_at"]}
    assert "Applications" not in "".join(capfd.readouterr())


def test_a_dry_run_does_not_connect(world, monkeypatch):
    no_connection(monkeypatch)
    monkeypatch.setenv("DB_SERVICE_URI", URI)
    monkeypatch.setattr(pipeline, "DRY_RUN", world[1] / "dry-run")
    pipeline.run(dry_run=True)
    assert (world[1] / "dry-run" / "data" / "health.json").exists()
    assert read(world[1])["status"] == "unavailable" and read(world[1])["applications"] == []


def test_application_data_is_written_only_to_the_site(world, monkeypatch, capfd):
    _, root = world
    monkeypatch.setattr(pipeline, "CACHE", root / "cache")
    sha = "feed" * 16
    row = {**FULL, "id": 918273645, "company": "MARKcompany", "role_title": "MARKrole", "job_url": "https://example.com/MARKurl",
           "shodha_job_id": "MARKjob:1", "job_description": "MARKtext", "pdf_sha256": sha, "applied_at": datetime(2001, 2, 3, tzinfo=timezone.utc)}
    markers = ("918273645", "MARKcompany", "MARKrole", "MARKurl", "MARKjob", "MARKtext", sha, "2001-02-03")
    monkeypatch.setattr(st.JsonStorage, "applications", lambda self: [row])
    # Keys and alerts on, so prompts and messages are checked too.
    monkeypatch.setenv("GEMINI_API_KEY", "made-up-key")
    outside, prompts = [], []

    def refuse(*a, **k):
        prompts.append(repr((a, k)))
        raise requests.ConnectionError("no network in tests")
    real, clock = pipeline.Gemini, itertools.count(0, 100)  # each look at the clock is 100 s later, so nothing waits
    monkeypatch.setattr(pipeline, "Gemini", lambda config, storage, timeout: real(config, storage, timeout, post=refuse, sleep=lambda seconds: None, clock=lambda: next(clock)))
    monkeypatch.setattr(pipeline.notify, "telegram", lambda *a, **k: outside.append(repr(a[:2])) or {"status": "ok", "note": "sent"})
    pipeline.run()
    site = "".join(p.read_text() for p in (root / "_site").rglob("*.json"))
    assert all(m in site for m in markers)
    elsewhere = [p for p in root.rglob("*") if p.is_file() and root / "_site" not in p.parents]
    assert any(p.is_relative_to(root / "data") for p in elsewhere) and outside and prompts
    seen = [str(p).encode() + (st.gzip.decompress(p.read_bytes()) if p.suffix == ".gz" else p.read_bytes()) for p in elsewhere]
    seen += [s.encode() for s in (*outside, *prompts, *capfd.readouterr())]
    assert not [m for m in markers for s in seen if m.encode() in s]


def test_closed_jobs_can_be_looked_up(world, monkeypatch):
    feed, root = world
    pipeline.run()
    feed["good"] = [raw("2")]
    for day in range(1, 5):
        days_later(monkeypatch, day)
        pipeline.run()
    closed = json.loads((root / "_site" / "data" / "closed.json").read_text())
    assert [(j["id"], j["title"], j["url"], j["company"]) for j in closed] == [("greenhouse-good:1", "FPGA Engineer", "https://x.example/1", "Good")]
