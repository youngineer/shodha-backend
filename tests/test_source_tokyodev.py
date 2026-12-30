import pytest

from radar.http import FetchError
from radar.sources import tokyodev

ENTRY = """  <entry>
    <id>tag:www.tokyodev.com,2005:Job/{id}</id>
    <published>{day}T15:11:53+09:00</published>
    <updated>{day}T15:11:53+09:00</updated>
    <link rel="alternate" type="text/html" href="https://www.tokyodev.com/companies/{slug}"/>
    <title>{title} at {company}</title>
    <summary>{summary}</summary>
    <author><name>{company}</name></author>
  </entry>"""
FEED = '<?xml version="1.0" encoding="UTF-8"?>\n<feed xml:lang="en-US" xmlns="http://www.w3.org/2005/Atom"><title>TokyoDev Jobs</title>{}</feed>'
GO = ENTRY.format(id=2506, day="2026-12-29", slug="moneyforward/jobs/backend-developer-go", title="Backend Developer (Go), Tokyo", company="Money Forward",
                  summary="Money Forward is hiring a Backend Developer (Go), Tokyo. Apply from abroad. No Japanese required. Partially remote ¥6.4M ~ ¥9.5M")
ROBOT = ENTRY.format(id=2449, day="2026-12-04", slug="telexistence/jobs/robotics-perception-engineer", title="Robotics Perception Engineer", company="Telexistence",
                     summary="Telexistence is hiring a Robotics Perception Engineer. Apply from abroad. Business required. No remote")


class FakeHttp:
    def __init__(self, text):
        self.text = text

    def get_text(self, url):
        assert url == tokyodev.FEED
        return self.text


def test_reads_the_feed():
    listing = tokyodev.fetch({}, FakeHttp(FEED.format(GO + ROBOT)))
    go, robot = listing[0]
    assert (go["ext_id"], go["company"], go["title"], go["posted_at"]) == ("2506", "Money Forward", "Backend Developer (Go), Tokyo", "2026-12-29")
    assert go["url"] == "https://www.tokyodev.com/companies/moneyforward/jobs/backend-developer-go"
    assert (go["work_mode"], go["country_codes"]) == ("Hybrid", ["JP"])
    assert (go["salary"]["salary_min"], go["salary"]["salary_max"], go["salary"]["salary_currency"]) == (6400000, 9500000, "JPY")
    assert robot["work_mode"] == "On-site" and robot["salary"]["salary_raw"] is None


def test_never_claims_the_whole_board():
    listing = tokyodev.fetch({}, FakeHttp(FEED.format(GO)))
    assert listing[1] is False and listing.reported is None


@pytest.mark.parametrize("text", ["<!DOCTYPE html><p>Just a moment<br>", FEED.format(""), FEED.format("<entry><title>x</title></entry>")])
def test_unexpected_answers_are_errors(text):
    with pytest.raises(FetchError):
        tokyodev.fetch({}, FakeHttp(text))
