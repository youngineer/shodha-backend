import pytest

from radar.http import FetchError
from radar.sources import teamtailor

ACME = {"name": "Acme", "source": "teamtailor", "slug": "acme"}
ITEM = """<item><title>FPGA &amp; ASIC Engineer %(n)s</title><description>&lt;p&gt;Write &lt;b&gt;VHDL&lt;/b&gt;.&lt;/p&gt;</description>
<pubDate>Wed, 14 Oct 2026 09:42:40 +0200</pubDate><link>https://acme.teamtailor.com/jobs/%(n)s-fpga-engineer</link><remoteStatus>%(mode)s</remoteStatus>
<guid>bf82e7e1-ff42-422b-9138-3dc895490fd4</guid><tt:locations><tt:location><tt:name>HQ</tt:name><tt:address>Main Street 1</tt:address><tt:zip>411 19</tt:zip>
<tt:city>Göteborg</tt:city><tt:country>Sweden</tt:country></tt:location><tt:location><tt:name>Singapore</tt:name><tt:city/><tt:country/></tt:location></tt:locations>
<tt:department>Hardware Engineering</tt:department><tt:role/></item>"""


def feed(numbers, mode="hybrid"):
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<rss version="2.0" xmlns:tt="https://teamtailor.com/locations"><channel><title>Acme</title>'
            f'<description>Current job openings</description>{"".join(ITEM % {"n": n, "mode": mode} for n in numbers)}</channel></rss>')


class FakeHttp:
    def __init__(self, *pages):
        self.pages, self.asked = list(pages), []

    def get_text(self, url):
        self.asked.append(url)
        return self.pages[len(self.asked) - 1]


def test_job():
    (job,), complete = teamtailor.fetch(ACME, FakeHttp(feed([8543167]), feed([])))
    assert complete and job == {
        "ext_id": "8543167", "title": "FPGA & ASIC Engineer 8543167", "url": "https://acme.teamtailor.com/jobs/8543167-fpga-engineer",
        "locations": ["Göteborg, Sweden", "Singapore"], "country_codes": [], "posted_at": "2026-10-14", "work_mode": "hybrid", "description": "Write VHDL."}


@pytest.mark.parametrize("word, mode", [("fully", "remote"), ("onsite", "on-site"), ("none", None)])
def test_work_mode(word, mode):
    assert teamtailor.fetch(ACME, FakeHttp(feed([1], word), feed([])))[0][0]["work_mode"] == mode


def test_pages_are_read_until_one_is_empty():
    http = FakeHttp(feed(range(100)), feed(range(99, 130)), feed([]))  # a job moved to the next page between requests
    jobs, complete = teamtailor.fetch(ACME, http)
    assert complete and len(jobs) == 130
    assert [u.split("offset=")[1] for u in http.asked] == ["0", "100", "131"]


def test_a_cut_off_listing_is_not_complete():
    assert teamtailor.fetch(ACME, FakeHttp(feed([1]), feed([2])), {"max_pages": 2})[1] is False
    assert teamtailor.fetch(ACME, FakeHttp(feed([1]), feed([1])))[1] is False  # offset was ignored


def test_an_empty_board_is_not_proof_that_the_jobs_are_gone():
    listing = teamtailor.fetch(ACME, FakeHttp(feed([])))
    assert (listing[0], listing[1]) == ([], False) and listing.note


def test_own_domain():
    own = {"name": "Acme", "source": "teamtailor", "host": "Careers.acme.example"}
    assert (teamtailor.company_key(own), teamtailor.home(own)) == ("careers.acme.example", "https://careers.acme.example/")


@pytest.mark.parametrize("text", ["<html>", "", "<urlset/>", "<rss/>", '<!DOCTYPE x [<!ENTITY a "b">]><rss><channel/></rss>',
                                  "<rss><channel><item><title>x</title><link>https://acme.teamtailor.com/</link></item></channel></rss>"])
def test_other_answers_are_errors(text):
    with pytest.raises(FetchError):
        teamtailor.fetch(ACME, FakeHttp(text))
