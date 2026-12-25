import json
from datetime import timedelta

import pytest

from radar import notify, pipeline
from radar.util import iso, load_config, now_utc

SETTINGS = load_config("settings.json")
NOW = now_utc()
GOOD = {"name": "Good", "source": "greenhouse", "slug": "good"}
BAD = {"name": "Bad", "source": "greenhouse", "slug": "bad"}
BOARDS = [{"investor": "Sequoia", "kind": "consider", "url": "https://b.example", "page": "https://b.example/jobs", "blocked": "terms"}]


def raw(ext_id="1", title="FPGA Engineer", description="Requirements: 0-2 years of experience with VHDL. " * 6, **kw):
    return {"ext_id": ext_id, "title": title, "url": f"https://x.example/{ext_id}", "locations": ["Singapore"], "country_codes": [],
            "posted_at": (NOW - timedelta(days=20)).date().isoformat(), "description": description, **kw}


@pytest.fixture
def world(tmp_path, monkeypatch):
    """An isolated project folder and a fake feed. No secrets, no network."""
    feed = {"good": [raw()]}

    class Adapter:
        @staticmethod
        def fetch(company, http, config=None):
            if company["slug"] not in feed:
                raise RuntimeError("feed changed shape")
            return feed[company["slug"]], True

    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text("x")
    monkeypatch.setattr(pipeline, "DATA", tmp_path / "data")
    monkeypatch.setattr(pipeline, "CACHE", tmp_path / "cache")  # it also holds the run lease, which test processes must not share
    monkeypatch.setattr(pipeline, "SITE_SRC", site)
    monkeypatch.setattr(pipeline, "SITE_OUT", tmp_path / "_site")
    monkeypatch.setattr(pipeline, "ADAPTERS", {"greenhouse": Adapter})
    monkeypatch.setattr(pipeline, "load_config", lambda name: {"companies.json": {"companies": [GOOD, BAD]}, "startups.json": {"companies": [], "checked_hosts": []},
                                                                  "vc_boards.json": {"boards": BOARDS}}.get(name, SETTINGS))
    for name in ("RAPIDAPI_KEY", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "GEMINI_API_KEY", "GEMINI_MODEL", "DB_SERVICE_URI", "LOGIN_PASSWORD", "SITE_URL", "CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_API_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    return feed, tmp_path


def test_runs_with_no_keys_and_survives_a_broken_source(world):
    _, root = world
    pipeline.run()
    health = json.loads((root / "data" / "health.json").read_text())
    assert health["sources"]["greenhouse-good"]["status"] == "ok"
    assert health["sources"]["greenhouse-bad"]["status"] == "failed"
    assert {f["status"] for f in health["features"].values()} == {"skipped"}
    jobs = list(published(root).values())
    assert len(jobs) == 1 and jobs[0]["for_me"]
    # Reader-only fields live in details/<group>.json, not in the list chunks.
    assert "points" not in jobs[0]
    detail = json.loads((root / "_site" / "data" / "details" / "greenhouse-good.json").read_text())[jobs[0]["id"]]
    assert "points" in detail


def test_zero_years_is_published_as_zero(world):
    _, root = world
    pipeline.run()
    assert list(published(root).values())[0]["min_years"] == 0


def test_senior_jobs_are_kept_and_excerpt_is_capped(world):
    feed, root = world
    feed["good"] = [raw(title="Principal FPGA Engineer", description="word " * 2000)]
    pipeline.run()
    job = json.loads((root / "data" / "jobs" / "greenhouse-good.json").read_text())["jobs"]["1"]
    assert job["level"] == "Staff+" and len(job["excerpt"]) <= 1200


def test_job_leaves_the_site_only_after_three_days(world, monkeypatch):
    feed, root = world
    pipeline.run()
    feed["good"] = [raw("2")]
    for day in range(1, 4):
        monkeypatch.setattr(pipeline, "now_utc", lambda d=day: NOW + timedelta(days=d))
        pipeline.run()
        ids = set(published(root))
        assert ("greenhouse-good:1" in ids) == (day < 3)


class Reply:
    status_code = 200

    def json(self):
        return {"candidates": [{"content": {"parts": [{"text": "Summary."}]}}]}


class NoDocs:
    """Storage without a saved pick."""
    load_doc = staticmethod(lambda name: {})
    save_doc = staticmethod(lambda name, value: None)


def alert(jobs, first_run, post):
    return notify.telegram(jobs, jobs, SETTINGS, first_run, 5, NoDocs, NOW, post, lambda seconds: None, lambda settings: {})


def test_telegram_skips_first_run_and_caps_jobs(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:abc")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "99999")
    sent = []
    post = lambda url, **kw: sent.append(kw["json"]) or Reply()
    job = {"title": "T", "company": "C", "city": None, "country": "Japan", "min_years": None, "url": "https://x.example/1"}
    jobs = [{**job, "id": f"x:{n}", "score": n} for n in range(15)]
    alert(jobs, True, post)
    assert sent == []
    alert(jobs, False, post)
    config = SETTINGS["telegram"]
    assert 1 < len(sent) <= config["messages_per_run"]
    assert "".join(m["text"] for m in sent).count("https://x.example/1") == config["jobs_per_message"] * config["messages_per_track"]


def test_a_telegram_refusal_is_explained(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:abcdef")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "987654321")

    class Refusal:
        status_code = 400

        @staticmethod
        def json():
            return {"ok": False, "description": "Bad Request: chat not found"}
    job = {"id": "x:1", "score": 1, "title": "T", "company": "C", "city": None, "country": "Japan", "min_years": None, "url": "https://x.example", "work_mode": "Remote", "salary_raw": "$1"}
    sent = []
    got = alert([job], False, lambda url, **kw: sent.append(kw["json"]["text"]) or Refusal())
    assert got["status"] == "failed" and "chat not found" in got["note"] and "press Start" in got["note"] and "abcdef" not in got["note"]
    assert "Japan · Remote" in sent[0] and "Pay: $1" in sent[0]


def published(root):
    data = root / "_site" / "data"
    manifest = json.loads((data / "jobs-index.json").read_text())
    rows = [j for chunk in manifest["chunks"] for j in json.loads((data / chunk["file"]).read_text())["jobs"]]
    return {j["id"]: j for j in rows}


def days_later(monkeypatch, days):
    monkeypatch.setattr(pipeline, "now_utc", lambda: NOW + timedelta(days=days))


def posted(days):
    return (NOW - timedelta(days=days)).date().isoformat()


def test_a_job_missing_once_leaves_the_default_view_at_once(world, monkeypatch):
    feed, root = world
    feed["good"] = [raw("1"), raw("2")]
    pipeline.run()
    feed["good"] = [raw("2")]
    days_later(monkeypatch, 1)
    pipeline.run()
    jobs = published(root)
    assert jobs["greenhouse-good:1"]["unlisted"] and "for_me" not in jobs["greenhouse-good:1"]
    assert jobs["greenhouse-good:2"]["for_me"] and "unlisted" not in jobs["greenhouse-good:2"]
    feed["good"] = [raw("1"), raw("2")]  # it was only a hiccup
    days_later(monkeypatch, 2)
    pipeline.run()
    assert published(root)["greenhouse-good:1"]["for_me"]


def test_a_failed_check_does_not_make_jobs_look_closed(world, monkeypatch):
    feed, root = world
    pipeline.run()
    del feed["good"]
    days_later(monkeypatch, 5)
    pipeline.run()
    assert published(root)["greenhouse-good:1"]["for_me"]


def test_old_postings_are_listed_but_not_in_the_default_view(world):
    feed, root = world
    feed["good"] = [raw("new", posted_at=posted(3)), raw("edge", posted_at=posted(179)), raw("old", posted_at=posted(182)), raw("undated", posted_at=None)]
    pipeline.run()
    jobs = published(root)
    assert {i.split(":")[1] for i, j in jobs.items() if j.get("for_me")} == {"new", "edge", "undated"}
    assert {i.split(":")[1] for i, j in jobs.items() if j.get("old")} == {"old"}


def test_newest_first_among_equal_scores(world):
    feed, root = world
    feed["good"] = [raw("a", posted_at=posted(90)), raw("b", posted_at=posted(2)), raw("c", posted_at=posted(30)), raw("d", posted_at=posted(1), title="Senior FPGA Engineer")]
    pipeline.run()
    assert [i.split(":")[1] for i in published(root)] == ["b", "c", "a", "d"]


def jsearch_job(storage, ext_id, url, now):
    store = pipeline.CompanyStore(storage, "jsearch")
    record = pipeline.build_record(raw(ext_id, url=url, desc_complete=True), "Good", "jsearch", "jsearch", None, SETTINGS, now)
    store.jobs[ext_id] = record
    store.save(1)


def test_jsearch_jobs_close_after_21_days_of_searches_without_them(world, monkeypatch):
    _, root = world
    searched = [0]
    monkeypatch.setattr(pipeline, "fetch_jsearch", lambda *a: {"status": "ok" if searched[0] else "failed", "note": ""})
    storage = pipeline.open_storage(pipeline.DATA, pipeline.CACHE)
    jsearch_job(storage, "j1", "https://other.example/zz", NOW)
    monkeypatch.setattr(pipeline, "ADAPTERS", {"greenhouse": type("Down", (), {"fetch": staticmethod(lambda *a: (_ for _ in ()).throw(RuntimeError()))})})
    for day, listed, searched[0] in ((40, True, 0), (21, True, 1), (22, False, 1)):  # an outage closes nothing
        days_later(monkeypatch, day)
        pipeline.run()
        assert ("jsearch:j1" in published(root)) == listed
    assert [j["id"] for j in pipeline.open_storage(pipeline.DATA, pipeline.CACHE).closed_jobs(iso(NOW))] == ["jsearch:j1"]


def test_a_board_copy_goes_together_with_the_employers_posting(world, monkeypatch):
    feed, root = world
    feed["good"] = [raw("1", url="https://boards.example/jobs/12345678"), raw("2")]
    pipeline.run()
    storage = pipeline.open_storage(pipeline.DATA, pipeline.CACHE)
    jsearch_job(storage, "copy", "https://jobs.example/view?id=12345678", NOW + timedelta(days=3))
    jsearch_job(storage, "other", "https://jobs.example/view?id=99999999", NOW + timedelta(days=3))
    feed["good"] = [raw("2")]
    for day in (1, 2, 3):
        days_later(monkeypatch, day)
        pipeline.run()
    ids = set(published(root))
    assert "greenhouse-good:1" not in ids and "jsearch:copy" not in ids


def test_jobs_are_priority_sharded_without_dropping_any_row():
    rows = [{"id": str(i), "title": "é" * 10, **({"for_me": True} if i % 3 == 0 else {})} for i in range(10)]
    size = len('{"id":"0","title":"éééééééééé","for_me":true}'.encode()) + 1
    chunks = pipeline.chunk_jobs(rows, size * 3)
    assert chunks[0][0] is True and all(r.get("for_me") for r in chunks[0][1])
    flat = [r["id"] for _, batch in chunks for r in batch]
    assert sorted(flat) == sorted(r["id"] for r in rows)
    assert all(not r.get("for_me") for is_for_me, batch in chunks if not is_for_me for r in batch)
    assert pipeline.CHUNK_BYTES < 5 * 1024 * 1024


class Model:
    """A Gemini that gives every posting the same answer, or fails. It never writes an overview."""
    key, answer, sent = "k", None, {}

    def __init__(self, *args):
        pass

    def ask(self, role, prompt, schema, max_output=0):
        if role == "overview" or not self.answer:
            raise pipeline.enrich.LlmError("no answer")
        return {"jobs": [{"n": n, **self.answer} for n in range(1, prompt.count("<<<") + 1)]}

    left = staticmethod(lambda role: 9)
    name = staticmethod(lambda role: role)
    report = staticmethod(lambda: "")


@pytest.fixture
def reads(monkeypatch):
    """How often the storage was asked for its open and closed jobs."""
    counts = {"open_jobs": 0, "closed_jobs": 0}

    def count(name, method):
        def counted(*args):
            counts[name] += 1
            return method(*args)
        monkeypatch.setattr(pipeline.JsonStorage, name, counted)
    for name in counts:
        count(name, getattr(pipeline.JsonStorage, name))
    return counts


def site_files(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted((root / "_site").rglob("*")) if p.is_file()}


def run_with_a_closed_job(feed, monkeypatch, reads):
    """The last run closes one posting and finds a new one. Only its reads are counted."""
    feed["good"] = [raw("gone"), raw("stays")]
    pipeline.run()
    feed["good"] = [raw("stays"), raw("new", title="RTL Design Engineer")]
    for day in (1, 2, 3):
        days_later(monkeypatch, day)
        reads.update(open_jobs=0, closed_jobs=0)
        pipeline.run()


def assert_same_as_a_fresh_build(root, now):
    written = site_files(root)
    pipeline.publish(pipeline.open_storage(pipeline.DATA, pipeline.CACHE), SETTINGS, now)
    assert site_files(root) == written
    return json.loads(written["_site/data/closed.json"])


@pytest.mark.parametrize("model", [False, True])
def test_jobs_are_read_once_when_no_reading_was_saved(world, monkeypatch, reads, model):
    feed, root = world
    if model:
        monkeypatch.setattr(pipeline, "Gemini", Model)  # it is asked, but fails
    run_with_a_closed_job(feed, monkeypatch, reads)
    # open: once to look up employers met on job boards, once for the list. closed: once to drop board copies, once for the trends.
    assert reads == {"open_jobs": 2, "closed_jobs": 2}
    closed = assert_same_as_a_fresh_build(root, NOW + timedelta(days=3))
    assert [j["id"] for j in closed] == ["greenhouse-good:gone"] and closed[0]["living_usd"]


def test_a_saved_reading_is_on_the_page_in_the_same_run(world, monkeypatch, reads):
    feed, root = world
    monkeypatch.setattr(Model, "answer", {"track": "FPGA/RTL", "level": "Mid", "fit": "Strong", "fit_reason": "VHDL work", "summary": "Writes VHDL."})
    monkeypatch.setattr(pipeline, "Gemini", Model)
    feed["good"] = [raw()]
    days_later(monkeypatch, 0)
    pipeline.run()
    assert reads == {"open_jobs": 3, "closed_jobs": 3}  # one more of each than without a saved reading
    detail = json.loads((root / "_site" / "data" / "details" / "greenhouse-good.json").read_text())["greenhouse-good:1"]
    assert detail["fit"] == "Strong" and detail["summary"] == "Writes VHDL."
    assert_same_as_a_fresh_build(root, NOW)


def test_publish_reads_what_it_is_not_given(world, monkeypatch, reads):
    feed, root = world
    run_with_a_closed_job(feed, monkeypatch, reads)
    storage, now = pipeline.open_storage(pipeline.DATA, pipeline.CACHE), NOW + timedelta(days=3)
    written = site_files(root)
    jobs = pipeline.publish(storage, SETTINGS, now)
    assert site_files(root) == written
    pipeline.publish(storage, SETTINGS, now, jobs)
    assert site_files(root) == written
