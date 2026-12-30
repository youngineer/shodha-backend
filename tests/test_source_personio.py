import pytest

from radar.http import FetchError
from radar.sources import personio

ACME = {"name": "Acme", "source": "personio", "slug": "acme"}
TEXT = "<jobDescription><name>Your mission</name><value>\n<![CDATA[<p>Write <b>firmware</b>.</p>]]>\n</value></jobDescription>"


def position(number=1782870, text=TEXT, office="Dresden, DE (primary site)", more="<office>Austin, TX</office>"):
    return f"""<position><id>{number}</id><subcompany>Acme GmbH</subcompany><office>{office}</office><additionalOffices>{more}</additionalOffices>
<department>R&amp;D</department><recruitingCategory>Chip Design</recruitingCategory><name>Digital Design Engineer (m/f/d)</name>
<jobDescriptions>{text}</jobDescriptions><employmentType>permanent</employmentType><seniority>experienced</seniority><schedule>full-time</schedule>
<createdAt>2026-10-18T11:33:38+00:00</createdAt></position>"""


def feed(*positions):
    return f'<?xml version="1.0" encoding="UTF-8"?>\n\n<workzag-jobs>{"".join(positions)}</workzag-jobs>'


class FakeHttp:
    def __init__(self, english, default=None):
        self.pages, self.asked = {"https://acme.jobs.personio.de/xml?language=en": english, "https://acme.jobs.personio.de/xml": default}, []

    def get_text(self, url):
        self.asked.append(url)
        return self.pages[url]


def test_position():
    http = FakeHttp(feed(position()))
    (job,), complete = personio.fetch(ACME, http)
    assert complete and len(http.asked) == 1
    assert job == {"ext_id": "1782870", "title": "Digital Design Engineer (m/f/d)", "url": "https://acme.jobs.personio.de/job/1782870",
                   "locations": ["Dresden, DE (primary site)", "Austin, TX"], "country_codes": [], "posted_at": "2026-10-18", "work_mode": None,
                   "description": "Your mission\nWrite firmware."}


def test_the_default_language_fills_missing_texts_and_jobs():
    german = TEXT.replace("Your mission", "Deine Mission")
    jobs, complete = personio.fetch(ACME, FakeHttp(feed(position(1), position(2, "")), feed(position(1, german), position(2, german), position(3, german))))
    assert complete and [(j["ext_id"], j["description"].split("\n")[0]) for j in jobs] == [("1", "Your mission"), ("2", "Deine Mission"), ("3", "Deine Mission")]


def test_country_prefixes_are_read_only_when_the_config_says_so():
    page = feed(position(office="JP-Tokio", more="<office>DE-Remote-Sachsen</office><office>NA-Remote-CO</office>"))
    job = personio.fetch({**ACME, "office_prefix": True}, FakeHttp(page))[0][0]
    assert (job["locations"], job["country_codes"]) == (["Tokio", "Remote Sachsen", "NA-Remote-CO"], ["JP", "DE"])
    assert personio.fetch(ACME, FakeHttp(page))[0][0]["country_codes"] == []


def test_hybrid_can_be_an_office():
    assert personio.fetch(ACME, FakeHttp(feed(position(more="<office>Hybrid</office>"))))[0][0]["work_mode"] == "Hybrid"


def test_an_empty_board_is_not_proof_that_the_jobs_are_gone():
    listing = personio.fetch(ACME, FakeHttp(feed(), feed()))
    assert (listing[0], listing[1]) == ([], False) and listing.note


def test_own_host():
    assert personio.home({"name": "Q", "host": "q.jobs.personio.com"}) == "https://q.jobs.personio.com/"


@pytest.mark.parametrize("text", ["<html>", "", "<rss/>", '<!DOCTYPE x [<!ENTITY a "b">]><workzag-jobs/>', feed("<position><id>1</id></position>")])
def test_other_answers_are_errors(text):
    with pytest.raises(FetchError):
        personio.fetch(ACME, FakeHttp(text))
