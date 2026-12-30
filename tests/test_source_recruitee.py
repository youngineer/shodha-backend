import pytest

from radar.http import FetchError
from radar.sources import recruitee

ACME = {"name": "Acme", "source": "recruitee", "slug": "Acme"}
OWN = {"name": "Qubits", "source": "recruitee", "host": "careers.qubits.example"}


class FakeHttp:
    def __init__(self, data):
        self.data, self.asked = data, []

    def get(self, url):
        self.asked.append(url)
        return self.data


def offer(**more):
    return {"id": 2886936, "title": "Quantum Engineer", "careers_url": "https://careers.qubits.example/o/quantum-engineer-4", "status": "published",
            "published_at": "2026-12-22 09:29:59 UTC", "city": "Delft", "country": "Netherlands", "country_code": "NL",
            "locations": [{"id": 1, "name": "Delft, NL", "state": "Zuid-Holland", "country": "Netherlands", "city": "Delft ", "country_code": "NL"},
                          {"id": 2, "name": "Boston", "state": "Massachusetts", "country": "United States", "city": "Boston", "country_code": "US"}],
            "salary": {"max": "6600", "min": "5000", "period": "month", "currency": "EUR"}, "hybrid": True, "remote": True, "on_site": False,
            "description": "<p>Build control stacks.</p>", "requirements": "<ul><li>Python</li></ul>",
            "translations": {"en": {"title": "Quantum Engineer", "description": "<p>Build control stacks.</p>", "requirements": "<ul><li>Python</li></ul>"}}, **more}


def test_offer():
    http = FakeHttp({"offers": [offer()]})
    listing = recruitee.fetch(OWN, http)
    (job,), complete = listing
    assert complete and listing.reported is None and http.asked == ["https://careers.qubits.example/api/offers/"]
    assert (job["ext_id"], job["posted_at"], job["work_mode"]) == ("2886936", "2026-12-22", "hybrid")
    assert (job["locations"], job["country_codes"]) == (["Delft, Netherlands", "Boston, United States"], ["NL", "US"])
    assert job["description"] == "Build control stacks.\nPython"
    assert (job["salary"]["salary_min"], job["salary"]["salary_max"], job["salary"]["salary_period"]) == (5000, 6600, "monthly")


def test_english_text_is_preferred_and_missing_fields_are_fine():
    french = offer(title="Ingénieur FPGA", locations=[], salary=None, hybrid=False, remote=False, published_at=None,
                   translations={"fr": {"title": "Ingénieur FPGA"}, "en": {"title": "FPGA Engineer", "description": "<p>Write VHDL.</p>", "requirements": None}}, requirements=None)
    (job,), _ = recruitee.fetch(ACME, FakeHttp({"offers": [french]}))
    assert (job["title"], job["description"], job["locations"], job["posted_at"], job["work_mode"]) == ("FPGA Engineer", "Write VHDL.", ["Delft, Netherlands"], None, None)


def test_host_and_key():
    assert (recruitee.company_key(ACME), recruitee.home(ACME)) == ("acme", "https://acme.recruitee.com/")
    assert recruitee.company_key(OWN) == "careers.qubits.example"


def test_an_empty_board_is_not_proof_that_the_jobs_are_gone():
    listing = recruitee.fetch(ACME, FakeHttp({"offers": []}))
    assert (listing[0], listing[1]) == ([], False) and listing.note


@pytest.mark.parametrize("data", [{"error": "Not Found"}, [], {"offers": None}, {"offers": [{"id": 1}]}, {"offers": ["x"]}])
def test_other_answers_are_errors(data):
    with pytest.raises(FetchError):
        recruitee.fetch(ACME, FakeHttp(data))
