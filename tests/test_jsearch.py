from datetime import date, timedelta

import pytest
import requests

from radar.sources import jsearch
from radar.util import load_config

CONFIG = load_config("settings.json")["jsearch"]
DAY = date(2026, 12, 24)


def quota(state, today=DAY, saves=None):
    saves = saves if saves is not None else []
    return jsearch.Quota(state, 6, 190, 5, lambda: saves.append(dict(state["requests_by_day"])), today)


class Reply:
    def __init__(self, status=200, jobs=(), headers=None):
        self.status_code, self.headers = status, headers or {}
        self._jobs = list(jobs)

    def json(self):
        return {"status": "OK", "data": {"jobs": self._jobs}}


class Session:
    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def get(self, url, **kw):
        self.calls.append(kw)
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, Exception):
            raise reply
        return reply


def run(state, session, today=DAY):
    return jsearch.fetch("key", CONFIG, state, lambda: None, 5, session, today)


def test_daily_cap():
    q = quota({})
    for _ in range(6):
        q.spend()
    with pytest.raises(jsearch.QuotaReached):
        q.spend()
    assert q.used_today() == 6


def test_counter_is_saved_before_each_request():
    saves = []
    quota({}, saves=saves).spend()
    assert saves == [{DAY.isoformat(): 1}]


def test_monthly_cap_uses_rolling_window():
    days = {(DAY - timedelta(days=i)).isoformat(): 10 for i in range(1, 20)}
    assert "monthly" in quota({"requests_by_day": days}).blocked_reason()
    old = {(DAY - timedelta(days=31 + i)).isoformat(): 10 for i in range(19)}
    assert quota({"requests_by_day": old}).blocked_reason() is None


def test_full_use_of_the_daily_cap_never_passes_the_monthly_cap():
    state, day = {}, DAY
    for _ in range(100):
        q = quota(state, day)
        while not q.blocked_reason():
            q.spend()
        assert q.used_in_window() <= 190
        day += timedelta(days=1)


def test_failures_are_counted():
    state = {}
    session = Session(requests.ConnectionError())
    _, health = run(state, session)
    assert state["requests_by_day"][DAY.isoformat()] == len(session.calls) == 6
    assert health["status"] == "failed"


def test_429_stops_at_once_and_waits():
    state = {}
    session = Session(Reply(429, headers={"x-ratelimit-requests-reset": "172800"}))
    run(state, session)
    assert len(session.calls) == 1
    assert state["exhausted_until"] == (DAY + timedelta(days=2)).isoformat()
    session = Session(Reply())
    run(state, session, DAY + timedelta(days=1))
    assert session.calls == []


def test_low_remaining_header_stops_the_rest():
    session = Session(Reply(headers={"X-RateLimit-Requests-Remaining": "5", "X-RateLimit-Requests-Reset": "100"}))
    run({}, session)
    assert len(session.calls) == 1


def test_runs_once_a_day():
    state, session = {}, Session(Reply())
    run(state, session)
    run(state, session)
    assert len(session.calls) == 6
    run(state, session, DAY + timedelta(days=1))
    assert len(session.calls) == 12


def test_daily_plan_and_rotation():
    seen_apac, seen_else = set(), set()
    for n in range(7):
        picks = jsearch.plan(CONFIG, {"runs": n})
        assert [k for k, _ in picks] == ["fpga"] * 4 + ["software", "fpga"]
        seen_apac |= {code for _, code in picks[:4]}
        seen_else.add(picks[5][1])
    assert seen_apac == set(CONFIG["apac_countries"])
    assert seen_else == set(CONFIG["elsewhere_countries"])


def test_one_page_per_search_and_empty_countries_reported():
    session = Session(Reply())
    _, health = run({}, session)
    assert all(call["params"]["num_pages"] == 1 for call in session.calls)
    assert "fpga Singapore" in health["empty_searches"]


def test_prefers_the_direct_employer_link():
    job = jsearch._raw_job({"job_id": "1", "job_title": "FPGA Engineer", "job_apply_link": "https://board.example/1", "job_apply_is_direct": False,
                            "apply_options": [{"apply_link": "https://employer.example/1", "publisher": "E", "is_direct": True}]})
    assert job["url"] == "https://employer.example/1" and job["direct_link"]
