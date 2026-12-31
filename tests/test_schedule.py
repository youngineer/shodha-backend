import json
import threading
import time
from collections import Counter
from datetime import timedelta

from radar import pipeline
from radar.sources import api_url, company_id
from radar.util import iso, load_config, now_utc
from tests.test_pipeline import GOOD, raw, world  # noqa: F401

SETTINGS = load_config("settings.json")
COMPANIES = load_config("companies.json")["companies"]
OFTEN = {company_id(x) for x in COMPANIES if x.get("group") in SETTINGS["schedule"]["every_run_groups"]}
NOW = now_utc()


def test_every_entry_is_unique_and_has_a_known_group():
    assert len({company_id(x) for x in COMPANIES}) == len(COMPANIES)
    assert {x.get("group") for x in COMPANIES} <= {None, *SETTINGS["schedule"]["every_run_groups"]}
    assert all(api_url(x).startswith("https://") for x in COMPANIES)


def test_priority_every_run_and_the_rest_once_a_day():
    health, seen = {}, Counter()
    for n in range(12):  # three days of runs, a few minutes early or late
        now = NOW + timedelta(hours=6 * n, minutes=(n * 7) % 13)
        due = [company_id(x) for x in pipeline.due_companies(COMPANIES, SETTINGS, now, health)]
        assert OFTEN <= set(due)
        assert len(set(due) - OFTEN) <= -(-(len(COMPANIES) - len(OFTEN)) // 4)
        if n >= 4:
            seen.update(set(due) - OFTEN)
        for cid in due:
            health[cid] = {"checked_at": iso(now)}
    rest = {company_id(x) for x in COMPANIES} - OFTEN
    assert set(seen) == rest and set(seen.values()) == {2}


def test_hosts_are_limited_and_get_one_request_at_a_time(monkeypatch):
    lock, active, worst = threading.Lock(), Counter(), {"hosts": 0, "same": 0}

    def fake(storage, company, http, *rest):
        lane = http.lane(api_url(company))
        with lock:
            active[lane] += 1
            worst["hosts"] = max(worst["hosts"], sum(v > 0 for v in active.values()))
            worst["same"] = max(worst["same"], active[lane])
        time.sleep(0.003)
        with lock:
            active[lane] -= 1
        return company_id(company), {"status": "ok"}
    monkeypatch.setattr(pipeline, "_run_company", fake)
    health = {}
    assert pipeline.fetch_companies(None, COMPANIES, SETTINGS, NOW, health, [lambda: "side"]) == ["side"]
    assert len(health) == len(COMPANIES)
    assert worst == {"hosts": SETTINGS["http"]["parallel_hosts"], "same": 1}


def test_trends_only_jobs_are_published_but_never_alerted(world, monkeypatch):  # noqa: F811
    feed, root = world
    monkeypatch.setattr(pipeline, "load_config", lambda name: {"companies": [{**GOOD, "trends_only": True}]} if name == "companies.json" else {"startups.json": {"companies": [], "checked_hosts": []}, "vc_boards.json": {"boards": []}}.get(name, SETTINGS))
    alerts = []
    monkeypatch.setattr(pipeline.notify, "telegram", lambda jobs, *a, **kw: alerts.append(jobs) or {"status": "ok", "note": ""})
    feed["good"] = [raw()]
    pipeline.run()
    job, = json.loads((root / "_site" / "data" / "jobs-0.json").read_text())["jobs"]
    assert job["trends_only"] and "for_me" not in job
    assert alerts == [[]]
    assert json.loads(next((root / "data" / "snapshots").glob("*.json")).read_text())["cells"]


def test_jobs_of_removed_employers_are_not_shown(world, monkeypatch):  # noqa: F811
    _, root = world
    pipeline.run()
    monkeypatch.setattr(pipeline, "load_config", lambda name: {"companies": []} if name == "companies.json" else {"startups.json": {"companies": [], "checked_hosts": []}, "vc_boards.json": {"boards": []}}.get(name, SETTINGS))
    pipeline.run()
    assert json.loads((root / "_site" / "data" / "jobs-0.json").read_text())["jobs"] == []
