import json
from urllib.parse import parse_qs, urlsplit

import pytest

from radar.http import FetchError
from radar.robots import Rules
from radar.sources import google

ROBOTS = """User-agent: *
Disallow: /about/careers/applications/jobs/results?page=
Disallow: /about/careers/applications/jobs/results/?page=
Disallow: /about/careers/applications/jobs/results?*&page=
Disallow: /about/careers/applications/jobs/results/?*&page="""
FILTERS = "<script>AF_initDataCallback({key: 'ds:0', hash: '1', data:[[[\"projects/x\",\"DeepMind\",\"deepmind\"]]], sideChannel: {}});</script>"


def row(number, title="RTL Design Engineer, Google Cloud", places=None):
    """A record as the live page had it on 30 December 2026, with the texts shortened."""
    return [str(number), title, "https://www.google.com/about/careers/applications/signin?jobId=x", [None, "<ul>\n<li>Write RTL &amp; review it.</li></ul>"],
            [None, "<h3>Minimum qualifications:</h3><ul>\n<li>2 years of experience with Verilog.</li></ul>"], "projects/x/companies/y", None, "Google", "en-US",
            places or [["Tel Aviv, Israel", ["Tel Aviv-Yafo, Israel"], "Tel Aviv-Yafo", None, "Tel Aviv District", "IL"],
                       ["Haifa, Israel", ["Haifa, Israel"], "Haifa", None, "Haifa District", "IL"]],
            [None, "<p>Join the silicon team.</p>"], [2], [1796198819, 0], [1798452474, 0], [1798452474, 0], [None, ""], None, None, [None, ""], [None, ""], 2]


def page(rows, total=None):
    data = json.dumps([rows or None, None, len(rows) if total is None else total, 20])
    links = "".join(f'<a href="jobs/results/{r[0]}-rtl-design-engineer-google-cloud?q=FPGA">' for r in rows)
    return f"<html>{links}{FILTERS}<script nonce=\"a\">AF_initDataCallback({{key: 'ds:1', hash: '2', data:{data}, sideChannel: {{}}}});</script></html>"


class FakeHttp:
    def __init__(self, answer):
        self.answer, self.asked = answer, []

    def get_text(self, url):
        assert Rules(ROBOTS).allows(url)
        query = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        self.asked.append((query["location"], query.get("q")))
        return self.answer(query["location"], query.get("q"))


def test_a_job_is_read_from_the_page():
    (job,), total = google.parse(page([row(108653865007489734)]))
    assert total == 1
    assert job == {"ext_id": "108653865007489734", "title": "RTL Design Engineer, Google Cloud",
                   "url": google.RESULTS + "108653865007489734-rtl-design-engineer-google-cloud", "path": "108653865007489734-rtl-design-engineer-google-cloud",
                   "locations": ["Tel Aviv, Israel", "Haifa, Israel"], "country_codes": ["IL"], "posted_at": "2026-12-02",
                   "description": "Join the silicon team.\nMinimum qualifications:\n2 years of experience with Verilog.\nWrite RTL & review it."}


def test_a_small_location_needs_one_request_and_a_large_one_is_split_by_term():
    def answer(location, term):
        if location == "Singapore":
            return page([row(1), row(2)])
        first = {None: 100, "FPGA": 110, "RTL": 200}[term]
        return page([row(n) for n in range(first, first + 20)], total=20 if term == "FPGA" else 33)

    http = FakeHttp(answer)
    result = google.fetch({}, http, {"locations": ["Singapore", "Japan"], "searches": ["FPGA", "RTL"]})
    jobs, complete = result
    assert http.asked == [("Singapore", None), ("Japan", None), ("Japan", "FPGA"), ("Japan", "RTL")]
    assert len(jobs) == len({j["ext_id"] for j in jobs}) == 2 + 30 + 20
    assert not complete and result.reported is None
    assert "Japan/RTL" in result.note and "Japan/FPGA" not in result.note


def test_a_search_without_matches_is_not_an_error():
    jobs, complete = google.fetch({}, FakeHttp(lambda *_: page([])), {"locations": ["Malaysia"]})
    assert jobs == [] and not complete


@pytest.mark.parametrize("text", ["<html>Sign in</html>", FILTERS, page([], total=7), page([["1", "Only a title"]]), page([[1, None] + [None] * 19])])
def test_an_unexpected_page_is_an_error_and_not_an_empty_board(text):
    with pytest.raises(FetchError):
        google.fetch({}, FakeHttp(lambda *_: text), {"locations": ["Japan"]})


def test_a_failure_midway_keeps_what_was_read_and_says_so():
    def answer(location, term):
        if location == "Japan":
            raise FetchError("www.google.com: HTTP 503", 503)
        return page([row(1)])

    result = google.fetch({}, FakeHttp(answer), {"locations": ["Singapore", "Japan"]})
    assert len(result[0]) == 1 and not result[1] and "503" in result.note
