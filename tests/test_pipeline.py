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
            "posted_at": "2026-12-01", "description": description, **kw}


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
    monkeypatch.setattr(pipeline, "SITE_SRC", site)
    monkeypatch.setattr(pipeline, "SITE_OUT", tmp_path / "_site")
    monkeypatch.setattr(pipeline, "ADAPTERS", {"greenhouse": Adapter})
    monkeypatch.setattr(pipeline, "load_config", lambda name: {"companies.json": {"companies": [GOOD, BAD]}, "startups.json": {"companies": [], "checked_hosts": []},
                                                                  "vc_boards.json": {"boards": BOARDS}}.get(name, SETTINGS))
    for name in ("RAPIDAPI_KEY", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "GEMINI_API_KEY", "GEMINI_MODEL", "DB_SERVICE_URI"):
        monkeypatch.delenv(name, raising=False)
    return feed, tmp_path


def test_runs_with_no_keys_and_survives_a_broken_source(world):
    _, root = world
    pipeline.run()
    health = json.loads((root / "data" / "health.json").read_text())
    assert health["sources"]["greenhouse-good"]["status"] == "ok"
    assert health["sources"]["greenhouse-bad"]["status"] == "failed"
    assert {f["status"] for f in health["features"].values()} == {"skipped"}
    jobs = json.loads((root / "_site" / "data" / "jobs.json").read_text())["jobs"]
    assert len(jobs) == 1 and jobs[0]["for_me"]


def test_zero_years_is_published_as_zero(world):
    _, root = world
    pipeline.run()
    assert json.loads((root / "_site" / "data" / "jobs.json").read_text())["jobs"][0]["min_years"] == 0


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
        ids = {j["id"] for j in json.loads((root / "_site" / "data" / "jobs.json").read_text())["jobs"]}
        assert ("greenhouse-good:1" in ids) == (day < 3)


class Reply:
    status_code = 200

    def json(self):
        return {"candidates": [{"content": {"parts": [{"text": "Summary."}]}}]}


def test_telegram_skips_first_run_and_caps_jobs(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:abc")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "99999")
    sent = []
    post = lambda url, **kw: sent.append(kw["json"]) or Reply()
    job = {"title": "T", "company": "C", "city": None, "country": "Japan", "min_years": None, "url": "https://x.example/1"}
    jobs = [{**job, "score": n} for n in range(15)]
    notify.telegram(jobs, SETTINGS, True, 5, post)
    assert sent == []
    notify.telegram(jobs, SETTINGS, False, 5, post)
    assert len(sent) == 1 and sent[0]["text"].count("https://x.example/1") == 10
    assert "parse_mode" not in sent[0]


def test_a_telegram_refusal_is_explained(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:abcdef")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "987654321")

    class Refusal:
        status_code = 400

        @staticmethod
        def json():
            return {"ok": False, "description": "Bad Request: chat not found"}
    job = {"score": 1, "title": "T", "company": "C", "city": None, "country": "Japan", "min_years": None, "url": "https://x.example", "work_mode": "Remote", "salary_raw": "$1"}
    sent = []
    got = notify.telegram([job], SETTINGS, False, 5, lambda url, **kw: sent.append(kw["json"]["text"]) or Refusal())
    assert got["status"] == "failed" and "chat not found" in got["note"] and "press Start" in got["note"] and "abcdef" not in got["note"]
    assert "Remote · $1" in sent[0]
