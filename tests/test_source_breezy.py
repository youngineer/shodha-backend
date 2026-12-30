import json

import pytest

from radar.http import FetchError
from radar.sources import breezy

ACME = {"name": "Acme", "source": "breezy", "slug": "acme"}
OTTAWA = {"id": "4b072ed2d066", "country": {"id": "CA", "name": "Canada"}, "state": {"id": "ON", "name": "Ontario"}, "city": "Ottawa", "primary": True, "is_remote": False, "name": "Ottawa, ON"}
REMOTE = {"country": {"id": "SG", "name": "Singapore"}, "is_remote": True, "remote_details": {"value": "remote-location", "label": "Fully remote, within chosen location(s)"}, "name": "Singapore"}
ITEM = {"id": "1911743f4827", "friendly_id": "1911743f4827-fpga-engineer", "name": "FPGA Engineer", "url": "https://acme.breezy.hr/p/1911743f4827-fpga-engineer",
        "published_date": "2026-11-25T20:44:04.281Z", "type": {"id": "fullTime", "name": "Full-Time"}, "location": OTTAWA, "department": "R&D",
        "salary": "$105,000 – $145,000 / year", "company": {"name": "Acme"}, "locations": [OTTAWA]}
POSTING = {"@context": "https://schema.org/", "@type": "JobPosting", "title": "FPGA Engineer", "description": "<p>Write\nVHDL.</p>", "datePosted": "2025-10-13"}


class FakeHttp:
    def __init__(self, data):
        self.data, self.asked = data, []

    def get(self, url):
        self.asked.append(url)
        return self.data

    get_text = get


def test_list():
    http = FakeHttp([ITEM, {**ITEM, "id": "2", "salary": "", "locations": [REMOTE, OTTAWA]}])
    jobs, complete = breezy.fetch(ACME, http)
    assert complete and http.asked == ["https://acme.breezy.hr/json"]
    first = jobs[0]
    assert (first["ext_id"], first["path"], first["posted_at"], first["description"]) == ("1911743f4827", "1911743f4827-fpga-engineer", "2026-11-25", None)
    assert (first["locations"], first["country_codes"], first["work_mode"]) == (["Ottawa, Ontario, Canada"], ["CA"], None)
    assert (first["salary"]["salary_min"], first["salary"]["salary_currency"], first["salary"]["salary_period"]) == (105000, "CAD", "yearly")
    assert (jobs[1]["country_codes"], jobs[1]["work_mode"], jobs[1]["salary"]) == (["SG", "CA"], "remote", None)


def test_describe_reads_the_structured_data():
    page = f'<html><script type="application/ld+json">{{"@type":"Organization"}}</script><script type="application/ld+json">{json.dumps(POSTING)}</script></html>'
    http = FakeHttp(page)
    detail = breezy.describe(ACME, http, ITEM["friendly_id"])
    assert (detail["title"], detail["description"], detail["open"]) == ("FPGA Engineer", "Write\nVHDL.", True)
    assert detail["posted_at"] is None  # the feed's own date is kept
    assert http.asked == [ITEM["url"]]


def test_a_page_without_job_data_is_an_error():
    with pytest.raises(FetchError):
        breezy.describe(ACME, FakeHttp("<html>Sign in</html>"), "x")


def test_an_empty_board_is_not_proof_that_the_jobs_are_gone():
    listing = breezy.fetch(ACME, FakeHttp([]))
    assert (listing[0], listing[1]) == ([], False) and listing.note


@pytest.mark.parametrize("data", [{}, None, {"jobs": []}, [{"id": "1"}], ["x"]])
def test_other_answers_are_errors(data):
    with pytest.raises(FetchError):
        breezy.fetch(ACME, FakeHttp(data))
