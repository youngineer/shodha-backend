"""Rules for sources that refuse us, close their jobs on a date, empty out or are no longer read."""
import copy
import json
from datetime import datetime, timedelta, timezone

import pytest

from radar import pipeline, shards, summary
from radar.http import FetchError
from radar.sources import ashby, careersgov, greenhouse, lever, smartrecruiters
from radar.sources.listing import Listing
from radar.util import iso, load_config
from tests.test_shards import Lab

REAL = load_config("settings.json")
NOW = datetime(2027, 1, 5, 6, tzinfo=timezone.utc)
GOV = {"name": "Careers@Gov", "group": "singapore", "source": "careersgov", "slug": "careersgov"}
CID = "careersgov-careersgov"


def at(text):
    return int(datetime.fromisoformat(text).timestamp() * 1000)


def listed(ext_id, closes=None, **kw):
    return careersgov._job({"id": ext_id, "jobSource": "hrp", "name": "Software Engineer", "agency": "GovTech", "closingTimestamp": closes, "activityTimestamp": at("2027-01-01T09:00+08:00"), **kw})


@pytest.fixture
def gov(tmp_path, monkeypatch):
    """A radar with Careers@Gov and an ordinary board, run in stages like on GitHub. `answer` is what the site says, or the error it gives."""
    lab = Lab(tmp_path, monkeypatch)
    lab.companies, lab.asked, lab.answer, lab.time = [GOV, {"name": "Good", "source": "greenhouse", "slug": "good", "group": "chips"}], [], [listed("1")], NOW

    class Site:
        @staticmethod
        def fetch(company, http, config=None):
            lab.asked.append(lab.time)
            if isinstance(lab.answer, Exception):
                raise lab.answer
            return lab.answer, True
    monkeypatch.setitem(pipeline.ADAPTERS, "careersgov", Site)
    for module in (pipeline, shards):
        monkeypatch.setattr(module, "now_utc", lambda: lab.time)

    def run(hours=6):
        lab.time += timedelta(hours=hours)
        lab.day += 1  # a folder of its own
        lab.stages()
        plan = shards.read_state(lab.state / "plan.json.gz")
        return lab.storage().load_doc("health")["sources"], {cid for ids in plan["shards"].values() for cid in ids}
    lab.run = run
    lab.shown = lambda: {j["id"] for f in (tmp_path / "stages" / "_site" / "data").glob("jobs-[0-9]*.json") for j in json.loads(f.read_text())["jobs"]}
    return lab


# Careers@Gov

def test_a_site_that_refuses_us_is_asked_once_a_day_until_it_answers(gov):
    gov.run()
    gov.answer = FetchError("GET jobs.careers.gov.sg/: HTTP 403", 403)
    entry = gov.run()[0][CID]
    assert entry["status"] == "failed" and entry["refused_since"] == iso(gov.time)
    first = gov.time
    for _ in range(3):
        sources, planned = gov.run()
        counts = summary._sources(sources, iso(gov.time), planned)
        assert sources[CID]["status"] == "deferred" and "asked once a day, next try after" in sources[CID]["note"]
        assert CID not in planned and counts["checked"] == 1 and counts["failed"] == counts["waiting"] == 0
        assert sources[CID]["last_success"] < iso(first) and f"{CID}:hrp-1" in gov.shown()
    assert len(gov.asked) == 2
    gov.answer = FetchError("GET jobs.careers.gov.sg/: HTTP 503 after 4 attempts", 503)  # not an answer either
    assert gov.run()[0][CID]["status"] == "failed" and gov.time - first == timedelta(hours=24)
    gov.run()
    assert len(gov.asked) == 3
    gov.answer = [listed("1")]
    entry = gov.run(18)[0][CID]
    assert entry["status"] == "ok" and "refused_since" not in entry
    gov.run()
    assert len(gov.asked) == 5  # back on every run


def test_an_ordinary_error_does_not_slow_the_checks_down(gov):
    gov.answer = FetchError("GET jobs.careers.gov.sg/: HTTP 500 after 4 attempts", 500)
    gov.run()
    gov.run()
    assert len(gov.asked) == 2


def test_only_careers_gov_has_these_rules():
    assert [k for k, v in REAL.items() if isinstance(v, dict) and ("daily_while_refused" in v or "close_after_closing_date" in v)] == ["careersgov"]
    board = {"name": "Good", "source": "greenhouse", "slug": "good"}
    health = {"greenhouse-good": {"refused_since": iso(NOW), "tried_at": iso(NOW)}}
    assert pipeline.resting(board, REAL, NOW + timedelta(hours=6), health) is None


@pytest.mark.parametrize("closes, last", [("2027-01-05T23:59:59+08:00", "2027-01-05"), ("2027-01-06T00:00:00+08:00", "2027-01-05"), ("2027-01-05T08:00:00+08:00", "2027-01-05")])
def test_a_job_is_open_through_its_last_day_in_singapore(closes, last):
    job = {"excerpt": listed("1", at(closes))["description"]}
    assert f"Closes: {last}" in job["excerpt"]
    assert not careersgov.closed_by_date(job, datetime(2027, 1, 5, 15, 59, tzinfo=timezone.utc))  # 23:59 in Singapore
    assert careersgov.closed_by_date(job, datetime(2027, 1, 5, 16, 0, tzinfo=timezone.utc))  # midnight


def test_a_job_without_a_closing_date_stays():
    far = datetime(2030, 1, 1, tzinfo=timezone.utc)
    for closes in (None, at("9999-12-30T00:00+08:00")):
        assert not careersgov.closed_by_date({"excerpt": listed("1", closes)["description"]}, far)
    assert not careersgov.closed_by_date({"excerpt": ""}, far) and not careersgov.closed_by_date({}, far)


def test_a_job_leaves_the_page_after_its_closing_date_also_while_the_site_is_down(gov):
    gov.answer = [listed("1", at("2027-01-06T23:59+08:00")), listed("2")]
    text = gov.feed["good"][0]["description"]
    gov.feed["good"] = [{**gov.feed["good"][0], "description": f"Closes: 2026-12-01\n{text}"}]
    gov.run()
    assert {f"{CID}:hrp-1", f"{CID}:hrp-2", "greenhouse-good:1"} <= gov.shown()
    gov.answer = FetchError("GET jobs.careers.gov.sg/: HTTP 403", 403)
    gov.run(30)
    assert f"{CID}:hrp-1" not in gov.shown() and {f"{CID}:hrp-2", "greenhouse-good:1"} <= gov.shown()  # the rule is for Careers@Gov only
    closed = gov.storage().load_company(CID)["jobs"]["hrp-1"]["closed_at"]
    assert closed == iso(gov.time)
    gov.answer = [listed("1", at("2027-01-06T23:59+08:00")), listed("2")]  # it answers again and still lists the old job
    gov.run(24)
    assert f"{CID}:hrp-1" not in gov.shown() and gov.storage().load_company(CID)["jobs"]["hrp-1"]["closed_at"] == closed
    gov.answer = [listed("1", at("2027-02-06T23:59+08:00")), listed("2")]  # extended
    gov.run()
    assert f"{CID}:hrp-1" in gov.shown()


# Small boards that turn empty

RULES = REAL["staleness"]


@pytest.fixture
def board(gov):
    """One ordinary board with `size` relevant jobs, checked every 6 hours."""
    good = gov.feed["good"][0]
    gov.companies = gov.companies[1:]
    gov.fill = lambda size: gov.feed.update(good=[{**good, "ext_id": str(n), "url": f"https://x.example/{n}"} for n in range(size)])
    gov.check = lambda hours=6: gov.run(hours)[0]["greenhouse-good"]
    return gov


def test_a_small_board_is_believed_to_be_empty_after_two_days(board):
    board.fill(9)
    board.check()
    board.fill(0)
    first = board.check()
    assert first["status"] == "partial" and "lasted 2 days" in first["note"] and first["empty_since"] == iso(board.time)
    assert [board.check(12)["status"] for _ in range(4)] == ["partial", "partial", "partial", "ok"]
    for _ in range(3):
        assert board.check(24)["status"] == "ok"  # it stays believed while the jobs wait for their three days
    assert not board.shown()
    board.fill(1)
    assert "empty_since" not in board.check()


def test_a_board_with_ten_jobs_still_waits_a_week(board):
    board.fill(10)
    board.check()
    board.fill(0)
    assert [board.check(24)["status"] for _ in range(8)] == ["partial"] * 8
    jobs = board.storage().load_company("greenhouse-good")["jobs"].values()
    assert len(jobs) == 10 and not any(j["closed_at"] or j["missing_days"] for j in jobs)
    assert board.check(24)["status"] == "ok"


@pytest.mark.parametrize("trouble", ["error", "cut off", "jobs"])
def test_anything_but_an_empty_list_starts_the_two_days_again(board, trouble):
    board.fill(3)
    board.check()
    board.fill(0)
    board.check()
    assert board.check(24)["status"] == "partial"
    if trouble == "error":
        del board.feed["good"]
        assert board.check(12)["status"] == "failed"
    elif trouble == "jobs":
        board.fill(3)
        assert board.check(12)["status"] == "ok"
    else:  # the machine stopped before its answer was saved
        board.time += timedelta(hours=12)
        board.day += 1
        board.prepare()
        board.merge()
        assert board.storage().load_doc("health")["sources"]["greenhouse-good"]["status"] == "deferred"
    assert "empty_since" not in board.storage().load_doc("health")["sources"]["greenhouse-good"]
    board.fill(0)
    assert [board.check(24)["status"] for _ in range(3)] == ["partial", "partial", "ok"]


def test_a_sitemap_without_jobs_still_waits_a_week(board, monkeypatch):
    monkeypatch.setattr(pipeline, "NO_PROOF_OF_EMPTY", ("greenhouse",))
    board.fill(3)
    board.check()
    board.fill(0)
    assert [board.check(24)["status"] for _ in range(4)] == ["partial"] * 4


@pytest.mark.parametrize("listing", [Listing([], False), Listing([], True, 2), Listing([], True, partial=True)])
def test_an_empty_list_that_says_something_else_is_not_believed(board, monkeypatch, listing):
    """The feed of an employer that may have left, a list that is short of its total, and a reading that was cut off."""
    board.fill(3)
    board.check()
    monkeypatch.setitem(pipeline.ADAPTERS, "greenhouse", type("Odd", (), {"fetch": staticmethod(lambda *a: listing)}))
    entries = [board.check(24) for _ in range(4)]
    assert all("empty_since" not in e and e["status"] == "partial" for e in entries)


@pytest.mark.parametrize("adapter, answers", [
    (ashby, [{}, {"jobs": None}, {"jobs": {}}, [], None, {"error": "x"}]), (greenhouse, [{}, {"jobs": None}, {"jobs": {}}, [], None]),
    (lever, [{}, {"ok": False, "error": "x"}, None, ""]), (smartrecruiters, [{}, {"content": None}, [], None])])
def test_a_malformed_answer_is_an_error_and_not_an_empty_board(adapter, answers):
    company = {"name": "X", "slug": "x"}
    for answer in answers:
        with pytest.raises(FetchError):
            adapter.fetch(company, type("Http", (), {"get": lambda self, url, answer=answer: answer})(), {"max_pages": 2})
    empty = [] if adapter is lever else {"jobs": [], "content": [], "totalFound": 0}
    assert list(adapter.fetch(company, type("Http", (), {"get": lambda self, url: empty})(), {"max_pages": 2})[0]) == []
