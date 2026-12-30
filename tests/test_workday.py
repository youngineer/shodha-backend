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


def posting(number, title="FPGA Engineer", posted="Posted Today"):
    return {"title": title, "postedOn": posted, "externalPath": f"/job/Penang-Malaysia/{title.replace(' ', '-')}_R{number}", "locationsText": "2 Locations", "bulletFields": [f"R{number}"]}


class FakeHttp:
    """Answers like the live API: total is only right on the first page of a search."""

    def __init__(self, postings, gone=(), stopped=False, total=None, fail_at=None):
        self.postings, self.gone, self.is_stopped = postings, set(gone), stopped
        self.total, self.fail_at = total or len(postings), fail_at
        self.searches, self.described = [], []

    def post(self, url, json):
        self.searches.append((json["searchText"], json["offset"], json["limit"]))
        if json["offset"] == self.fail_at:
            raise LaneStopped("stopped", 429)
        page = self.postings[json["offset"]: json["offset"] + json["limit"]]
        return {"total": self.total if json["offset"] == 0 else 0, "jobPostings": page}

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
    s["workday"].update(searches=["FPGA"], max_new_descriptions_per_company=5, full_sweep_hours=-1)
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


def test_every_page_is_read_until_the_reported_total(settings):
    listing = workday.fetch(COMPANY, FakeHttp([posting(n) for n in range(911)]), settings["workday"])
    jobs, complete = listing
    assert len(jobs) == listing.reported == 911 and complete and not listing.partial


def test_fewer_postings_than_the_site_reports_is_flagged(settings):
    listing = workday.fetch(COMPANY, FakeHttp([posting(n) for n in range(100)], total=200), settings["workday"])
    assert listing.partial and not listing[1] and "says 200 jobs but its pages held 100" in listing.note


def test_a_board_that_shows_only_part_is_searched_too(settings):
    settings["workday"]["board_cap"] = 40
    http = FakeHttp([posting(n) for n in range(40)])
    listing = workday.fetch(COMPANY, http, settings["workday"])
    assert {term for term, *_ in http.searches} == {"", "FPGA"}
    assert not listing[1] and not listing.partial


def test_an_unexpected_answer_is_an_error_and_not_an_empty_board(settings):
    http = FakeHttp([])
    http.post = lambda url, json: {"error": "x"}
    with pytest.raises(FetchError):
        workday.fetch(COMPANY, http, settings["workday"])


def test_an_interrupted_reading_keeps_its_jobs_and_continues_later(settings):
    postings = [posting(n) for n in range(70)]
    entry = pipeline.update_company(STORAGE, COMPANY, FakeHttp(postings, fail_at=40), settings, NOW, time.monotonic() + 60)
    assert entry["status"] == "partial" and entry["open_jobs"] == 40
    http = FakeHttp(postings)
    entry = pipeline.update_company(STORAGE, COMPANY, http, settings, NOW, time.monotonic() + 60)
    assert [offset for _, offset, _ in http.searches] == [0, 20, 40, 60]  # the first page tells the total, and one page is read twice
    assert entry["status"] == "ok" and entry["open_jobs"] == 70


def test_a_short_check_stops_at_known_postings_and_closes_nothing(settings):
    settings["workday"]["full_sweep_hours"] = 48
    old = [posting(n, posted="Posted 5 Days Ago") for n in range(100)]
    update(FakeHttp(old), settings)
    http = FakeHttp([posting(500), posting(501), *old[2:]])  # two are new, two are gone
    for day in (0, 1, 1):
        jobs = update(http, settings, NOW + timedelta(days=day))
    assert "R500" in jobs and not any(j["closed_at"] or j["missing_days"] for j in jobs.values())
    assert [offset for _, offset, _ in http.searches] == [0, 20, 0, 0]


def test_a_list_that_is_not_newest_first_is_read_in_full(settings):
    settings["workday"]["full_sweep_hours"] = 48
    mixed = [posting(n, posted=f"Posted {5 + n % 3} Days Ago") for n in range(60)]
    update(FakeHttp(mixed), settings)
    http = FakeHttp(mixed)
    update(http, settings)
    assert [offset for _, offset, _ in http.searches] == [0, 20, 40]


def test_a_description_that_had_to_wait_is_fetched_by_the_next_short_check(settings):
    settings["workday"].update(full_sweep_hours=48, max_new_descriptions_per_company=2)
    board = [posting(n, "Design Engineer") for n in range(5)]  # not saved without a description
    for total in (2, 4, 5):
        assert len(update(FakeHttp(board), settings)) == total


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
    update(FakeHttp([posting(1), posting(2)]), settings)
    many = [posting(n) for n in range(10, 40)]
    for day in (1, 2, 3):
        jobs = update(FakeHttp(many, gone={"R1"}, total=100), settings, NOW + timedelta(days=day))
    assert jobs["R1"]["closed_at"]
    assert not jobs["R2"]["closed_at"]


def test_a_stopped_platform_never_closes_jobs(settings):
    update(FakeHttp([posting(1)]), settings)
    many = [posting(n) for n in range(10, 40)]
    for day in (1, 2, 3, 4):
        jobs = update(FakeHttp(many, stopped=True, total=100), settings, NOW + timedelta(days=day))
    assert not jobs["R1"]["closed_at"] and jobs["R1"]["missing_days"] == []
