import pytest

from radar.http import FetchError
from radar.sources import workable

ACME = {"name": "Acme", "source": "workable", "slug": "acme"}
URL = "https://apply.workable.com/api/v1/widget/accounts/acme?details=true"


class FakeHttp:
    def __init__(self, data):
        self.data, self.asked = data, []

    def get(self, url):
        self.asked.append(url)
        return self.data


def row(code="6AA6C97AC3", city="Stamford", country="United States", iso="US", **more):
    return {"title": " C++ Software Engineer ", "shortcode": code, "code": "", "employment_type": "Full-time", "telecommuting": False,
            "department": "Technology", "url": f"https://apply.workable.com/j/{code}", "published_on": "2026-11-02", "created_at": "2026-11-01",
            "country": country, "city": city, "state": "", "locations": [{"country": country, "countryCode": iso, "city": city, "region": None, "hidden": False}],
            "description": "<h3>The Role</h3><p>Write low latency C++.</p>", **more}


def test_a_job_in_two_cities_is_one_job():
    http = FakeHttp({"name": "Acme", "description": "", "jobs": [row(), row(city="New York"), {**row("AF6898397F", "Singapore", "Singapore", "SG", telecommuting=True), "code": "R-7"}]})
    listing = workable.fetch(ACME, http)
    jobs, complete = listing
    assert complete and listing.reported is None and http.asked == [URL]
    assert jobs[0] == {"ext_id": "6AA6C97AC3", "title": "C++ Software Engineer", "url": "https://apply.workable.com/acme/j/6AA6C97AC3/",
                       "locations": ["Stamford, United States", "New York, United States"], "country_codes": ["US"], "posted_at": "2026-11-02",
                       "work_mode": None, "description": "The Role\nWrite low latency C++.", "req_id": None}
    assert (jobs[1]["country_codes"], jobs[1]["work_mode"], jobs[1]["req_id"]) == (["SG"], "remote", "R-7")


def test_a_hidden_or_missing_location_falls_back_to_the_country():
    hidden = row(city="", locations=[{"country": "United States", "countryCode": "US", "city": "Dover", "hidden": True}])
    assert workable.fetch(ACME, FakeHttp({"jobs": [hidden]}))[0][0]["locations"] == ["United States"]


def test_an_empty_board_is_not_proof_that_the_jobs_are_gone():
    listing = workable.fetch(ACME, FakeHttp({"name": "Acme", "jobs": []}))
    assert (listing[0], listing[1]) == ([], False) and listing.note


@pytest.mark.parametrize("data", [{"error": "x"}, [], None, {"jobs": None}, {"jobs": [{"title": "x"}]}, {"jobs": ["x"]}])
def test_other_answers_are_errors(data):
    with pytest.raises(FetchError):
        workable.fetch(ACME, FakeHttp(data))
