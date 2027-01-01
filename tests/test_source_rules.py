"""Rules for sources that refuse us, close their jobs on a date, empty out or are no longer read."""
import copy
import json
from datetime import datetime, timedelta, timezone

import pytest

from radar import pipeline, shards, summary
from radar.http import FetchError
from radar.sources import careersgov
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
