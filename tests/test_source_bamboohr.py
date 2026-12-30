import pytest

from radar.http import FetchError
from radar.sources import bamboohr

ACME = {"name": "Acme", "source": "bamboohr", "slug": "acme"}
ROW = {"id": "148", "jobOpeningName": "Quantum Sensing Intern ", "departmentLabel": "Product", "employmentStatusLabel": "Intern",
       "location": {"city": "Stuttgart", "state": "Baden-Württemberg"}, "atsLocation": {"country": None, "state": None, "province": None, "city": None},
       "isRemote": None, "locationType": "2"}
DETAIL = {"meta": {}, "result": {"jobOpening": {
    "jobOpeningShareUrl": "https://acme.bamboohr.com/careers/148", "jobOpeningName": "Quantum Sensing Intern", "jobOpeningStatus": "Open",
    "location": {"city": "Stuttgart", "state": "Baden-Württemberg", "postalCode": "70569", "addressCountry": "Germany"}, "atsLocation": {"country": None},
    "description": "<p>Build sensors.</p>", "compensation": "€20 per hour", "datePosted": "2026-11-14", "locationType": "2"}, "formFields": {}}}


class FakeHttp:
    def __init__(self, data):
        self.data, self.asked = data, []

    def get(self, url):
        self.asked.append(url)
        return self.data


def answer(total, *rows):
    return {"meta": {"totalCount": total}, "result": list(rows)}


def test_list():
    http = FakeHttp(answer(2, ROW, {**ROW, "id": "310", "location": {"city": None, "state": None}, "atsLocation": {"country": "Switzerland"}, "locationType": "1"}))
    listing = bamboohr.fetch(ACME, http)
    jobs, complete = listing
    assert complete and listing.reported == 2 and http.asked == ["https://acme.bamboohr.com/careers/list"]
    assert jobs[0] == {"ext_id": "148", "title": "Quantum Sensing Intern", "url": "https://acme.bamboohr.com/careers/148", "path": "148",
                       "locations": ["Stuttgart, Baden-Württemberg"], "country_codes": [], "posted_at": None, "description": None, "work_mode": "hybrid"}
    assert (jobs[1]["locations"], jobs[1]["work_mode"]) == (["Switzerland"], "remote")


def test_fewer_jobs_than_reported_is_not_complete():
    listing = bamboohr.fetch(ACME, FakeHttp(answer(3, ROW)))
    assert listing[1] is False and listing.reported == 3


def test_a_stated_zero_is_believed():
    assert tuple(bamboohr.fetch(ACME, FakeHttp(answer(0)))) == ([], True)


def test_describe():
    http = FakeHttp(DETAIL)
    assert bamboohr.describe(ACME, http, "148") == {
        "title": "Quantum Sensing Intern", "locations": ["Stuttgart, Baden-Württemberg, Germany"], "posted_at": "2026-11-14",
        "description": "Compensation: €20 per hour\nBuild sensors.", "work_mode": "hybrid", "open": True}
    assert http.asked == ["https://acme.bamboohr.com/careers/148/detail"]


@pytest.mark.parametrize("data", [{}, [], None, {"meta": {}, "result": []}, answer(1, {"id": "1"}), {"meta": {"totalCount": 1}, "result": None}])
def test_other_answers_are_errors(data):
    with pytest.raises(FetchError):
        bamboohr.fetch(ACME, FakeHttp(data))
    with pytest.raises(FetchError):
        bamboohr.describe(ACME, FakeHttp(data), "1")
