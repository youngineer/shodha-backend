import copy
import time
from datetime import timedelta

import pytest

from radar import pipeline
from radar.http import FetchError, LaneStopped
from radar.sources import workday
from radar.storage import JsonStorage
from radar.store import CompanyStore
from radar.util import load_config, now_utc

COMPANY = {"name": "Altera", "source": "workday", "tenant": "altera", "server": "wd1", "site": "Altera"}
NOW = now_utc()


def posting(number, title="FPGA Engineer"):
    return {"title": title, "externalPath": f"/job/Penang-Malaysia/{title.replace(' ', '-')}_R{number}", "locationsText": "2 Locations", "bulletFields": [f"R{number}"]}


class FakeHttp:
    """Answers like the live API: total is only right on the first page of a search."""

    def __init__(self, postings, gone=(), stopped=False):
        self.postings, self.gone, self.is_stopped = postings, set(gone), stopped
        self.searches, self.described = [], []

    def post(self, url, json):
        self.searches.append((json["searchText"], json["offset"], json["limit"]))
        page = self.postings[json["offset"]: json["offset"] + json["limit"]]
        return {"total": len(self.postings) if json["offset"] == 0 else 0, "jobPostings": page}

    def get(self, url):
        self.described.append(url)
        if self.is_stopped:
            raise LaneStopped("stopped", 429)
        if url.rsplit("_", 1)[-1] in self.gone:
            raise FetchError("gone", 404)
        return {"jobPostingInfo": {"title": "FPGA Engineer", "location": "Penang", "additionalLocations": ["San Jose, California, United States"], "startDate": "2026-12-01",
                                   "jobRequisitionLocation": {"country": {"descriptor": "Malaysia"}}, "posted": True,
                                   "jobDescription": "<p>Design RTL in <b>SystemVerilog</b>.</p><ul><li>1+ years of experience with Quartus</li></ul>" + "<p>More about the team.</p>" * 12}}

    def stopped(self, url):
        return self.is_stopped

    def require_allowed(self, url):
        pass


@pytest.fixture
def settings(tmp_path, monkeypatch):
    global STORAGE
    STORAGE = JsonStorage(tmp_path / "data", tmp_path / "cache")
    s = copy.deepcopy(load_config("settings.json"))
    s["workday"].update(searches=["FPGA"], max_pages_per_search=3, max_new_descriptions_per_company=5, list_whole_board_up_to=0)
    return s


def update(http, settings, now=NOW):
    pipeline.update_company(STORAGE, COMPANY, http, settings, now, time.monotonic() + 60)
    return CompanyStore(STORAGE, "workday-altera-altera").jobs


def test_paging_uses_the_first_total_and_at_most_20_per_page(settings):
    http = FakeHttp([posting(n) for n in range(45)])
    jobs, complete = workday.fetch(COMPANY, http, settings["workday"])
    assert [offset for _, offset, _ in http.searches] == [0, 20, 40]
    assert all(limit == 20 for _, _, limit in http.searches)
    assert len(jobs) == 45 and complete


def test_a_cut_off_search_is_reported_as_incomplete(settings):
    _, complete = workday.fetch(COMPANY, FakeHttp([posting(n) for n in range(100)]), settings["workday"])
    assert not complete


def test_details_replace_the_vague_location(settings):
    job = update(FakeHttp([posting(1)]), settings)["R1"]
    assert (job["country"], job["region"], job["min_years"], job["track"]) == ("Malaysia", "APAC", 1, "FPGA/RTL")
    assert job["desc_complete"] and "Quartus" in job["skills"]
    assert job["url"] == "https://altera.wd1.myworkdayjobs.com/Altera/job/Penang-Malaysia/FPGA-Engineer_R1"


def test_descriptions_are_fetched_once(settings):
    update(FakeHttp([posting(1)]), settings)
    http = FakeHttp([posting(1)])
    update(http, settings, NOW + timedelta(days=1))
    assert http.described == []


def test_jobs_over_the_description_limit_are_still_listed(settings):
    jobs = update(FakeHttp([posting(n) for n in range(8)]), settings)
    assert len(jobs) == 8
    assert sum(j["desc_complete"] for j in jobs.values()) == 5
    waiting = next(j for j in jobs.values() if not j["desc_complete"])
    assert waiting["country"] == "Malaysia"  # read from the path


def test_irrelevant_generic_titles_are_remembered(settings, monkeypatch):
    detail = {"title": "Design Engineer", "locations": ["Penang, Malaysia"], "posted_at": None, "description": "Design sheet metal parts. " * 20, "open": True}
    monkeypatch.setattr(workday, "describe", lambda *a: dict(detail))
    assert update(FakeHttp([posting(1, "Design Engineer")]), settings) == {}
    assert CompanyStore(STORAGE, "workday-altera-altera").skipped == {"R1"}


def test_missing_job_is_checked_directly_when_the_search_was_cut_off(settings):
    settings["workday"]["max_pages_per_search"] = 1
    update(FakeHttp([posting(1), posting(2)]), settings)
    many = [posting(n) for n in range(10, 40)]
    for day in (1, 2, 3):
        jobs = update(FakeHttp(many, gone={"R1"}), settings, NOW + timedelta(days=day))
    assert jobs["R1"]["closed_at"]
    assert not jobs["R2"]["closed_at"]


def test_a_stopped_platform_never_closes_jobs(settings):
    settings["workday"]["max_pages_per_search"] = 1
    update(FakeHttp([posting(1)]), settings)
    many = [posting(n) for n in range(10, 40)]
    for day in (1, 2, 3, 4):
        jobs = update(FakeHttp(many, stopped=True), settings, NOW + timedelta(days=day))
    assert not jobs["R1"]["closed_at"] and jobs["R1"]["missing_days"] == []
