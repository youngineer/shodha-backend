from datetime import datetime, timedelta, timezone

import pytest

from radar.dedupe import merge, merge_closed
from radar.http import FetchError, Http, LaneStopped
from radar.sources.workday import ext_id
from radar.store import mark_missing, mark_seen
from radar.util import html_to_text, redact

NOW = datetime(2026, 12, 24, 6, tzinfo=timezone.utc)


def job(**kw):
    base = {"id": "greenhouse-imc:1", "source": "greenhouse", "company": "IMC Trading", "title": "FPGA Engineer", "url": "https://imc.example/jobs/1",
            "country": "Australia", "countries": ["Australia"], "city": "Sydney", "locations": ["Sydney"], "first_seen": "2026-12-20T00:00:00Z"}
    return {**base, **kw}


def jsearch_copy(**kw):
    return job(**{"id": "jsearch:a", "source": "jsearch", "company": "IMC", "url": "https://linkedin.example/view/9", "direct_link": False, **kw})


def test_merge_keeps_the_employer_link():
    out = merge([jsearch_copy(), job()])
    assert len(out) == 1
    assert out[0]["url"] == "https://imc.example/jobs/1"
    assert out[0]["sources"] == ["greenhouse", "jsearch"]


def test_merge_keeps_the_earliest_first_seen():
    assert merge([job(), jsearch_copy(first_seen="2026-12-01T00:00:00Z")])[0]["first_seen"] == "2026-12-01T00:00:00Z"


def test_merge_matches_by_posting_number():
    a = job(url="https://job-boards.eu.greenhouse.io/imc/jobs/5036428101", title="FPGA Engineer - Sydney")
    b = jsearch_copy(url="https://careers.imc.example/jobs/5036428101?utm_source=x")
    assert len(merge([a, b])) == 1


def test_different_places_or_titles_stay_separate():
    assert len(merge([job(), jsearch_copy(country="Singapore", countries=["Singapore"], city=None)])) == 2
    assert len(merge([job(), jsearch_copy(title="Senior FPGA Engineer")])) == 2


def test_separate_openings_in_one_employer_feed_are_kept():
    assert len(merge([job(), job(id="greenhouse-imc:2", url="https://imc.example/jobs/2")])) == 2


def test_two_jsearch_copies_prefer_the_direct_link():
    out = merge([jsearch_copy(), jsearch_copy(id="jsearch:b", url="https://imc.example/x", direct_link=True)])
    assert [j["url"] for j in out] == ["https://imc.example/x"]


CLOSED = "2026-12-22T00:00:00Z"


def test_closed_copies_count_once():
    out = merge_closed([jsearch_copy(closed_at="2026-12-23T00:00:00Z"), job(closed_at=CLOSED)], [])
    assert [(j["id"], j["closed_at"]) for j in out] == [("greenhouse-imc:1", CLOSED)]


def test_closed_copy_of_an_open_job_is_left_out():
    assert merge_closed([jsearch_copy(closed_at=CLOSED)], [job()]) == []


def test_a_job_the_employer_closed_stays_even_if_a_copy_is_open():
    assert len(merge_closed([job(closed_at=CLOSED)], [jsearch_copy()])) == 1


def test_an_open_job_hides_only_one_closed_a16z_opening():
    closed = [job(id=f"a16z:{n}", source="a16z", url=f"https://a16z.example/{n}", closed_at=CLOSED) for n in (1, 2, 3)]
    assert len(merge_closed(closed, [job()])) == 2


def test_closing_late_does_not_make_listings_overlap():
    old = jsearch_copy(first_seen="2026-11-01T00:00:00Z", last_seen="2026-12-01", closed_at="2026-12-23T00:00:00Z")
    assert len(merge_closed([old], [job(first_seen="2026-12-15T00:00:00Z")])) == 1


def test_closed_aggregator_copies_keep_the_last_closing_date():
    out = merge_closed([jsearch_copy(direct_link=True, closed_at="2026-12-21T00:00:00Z"),
                        jsearch_copy(id="jsearch:b", url="https://other.example/x", closed_at=CLOSED)], [])
    assert [j["closed_at"] for j in out] == [CLOSED]


def test_a_copy_of_an_open_job_is_not_folded_into_another_closed_one():
    copy = jsearch_copy(url="https://imc.example/jobs/2", first_seen="2026-06-01T00:00:00Z", closed_at=CLOSED)
    out = merge_closed([copy, job(closed_at=CLOSED)], [job(id="greenhouse-imc:2", url="https://imc.example/jobs/2")])
    assert [(j["id"], j["first_seen"]) for j in out] == [("greenhouse-imc:1", "2026-12-20T00:00:00Z")]


def test_unknown_employers_are_not_the_same_company():
    jobs = [jsearch_copy(id=f"jsearch:{n}", company="Unknown employer", url=f"https://x.example/{n}", closed_at=CLOSED) for n in "ab"]
    assert len(merge_closed(jobs, [])) == 2


def test_the_same_title_at_another_time_is_a_new_opening():
    old = {"first_seen": "2026-01-01T00:00:00Z", "closed_at": "2026-02-01T00:00:00Z"}
    assert len(merge_closed([jsearch_copy(**old)], [job()])) == 1
    assert len(merge_closed([jsearch_copy(**old), job(closed_at=CLOSED)], [])) == 2


def test_job_closes_after_three_days_of_successful_fetches():
    record = {}
    mark_seen(record, NOW)
    assert not mark_missing(record, NOW, 3)
    assert not mark_missing(record, NOW + timedelta(hours=6), 3)  # same day counts once
    assert not mark_missing(record, NOW + timedelta(days=1), 3)
    assert mark_missing(record, NOW + timedelta(days=5), 3)  # days without a fetch do not count
    assert record["closed_at"]
    mark_seen(record, NOW + timedelta(days=6))
    assert record["closed_at"] is None and record["missing_days"] == []


def test_workday_id_survives_a_title_change():
    assert ext_id("/job/Penang/FPGA-Engineer_JR0289727") == ext_id("/job/Penang/Sr-FPGA-Engineer_JR0289727") == "JR0289727"


def test_html_to_text_handles_double_escaping():
    assert html_to_text("&lt;p&gt;3+ years&lt;/p&gt;&lt;ul&gt;&lt;li&gt;C &amp;amp; C++&lt;/li&gt;&lt;/ul&gt;") == "3+ years\nC & C++"


def test_redact_hides_keys(monkeypatch):
    monkeypatch.setenv("RAPIDAPI_KEY", "supersecret")
    text = redact("GET https://api.telegram.org/bot12:AB/sendMessage and https://x.example/a?key=supersecret supersecret")
    assert "supersecret" not in text and "12:AB" not in text


CONFIG = {"timeout_connect": 1, "timeout_read": 1, "max_attempts": 4, "delay_seconds": {"myworkdayjobs.com": 3, "default": 0},
          "parallel_companies": 1, "challenge_wait_seconds": 45, "challenges_before_stopping": 3}


class FakeReply:
    def __init__(self, status, headers=None):
        self.status_code, self.headers = status, headers or {}

    def json(self):
        return {"ok": True}


def client(replies):
    clock = {"t": 0.0}
    http = Http(CONFIG, sleep=lambda s: clock.__setitem__("t", clock["t"] + s), clock=lambda: clock["t"])
    calls = []

    class S:
        def request(self, method, url, **kw):
            calls.append(clock["t"])
            return replies.pop(0)
    http._session = lambda: S()
    return http, calls


def test_backs_off_on_429_then_succeeds():
    http, calls = client([FakeReply(429, {"Retry-After": "30"}), FakeReply(200)])
    assert http.get("https://a.example/x") == {"ok": True}
    assert calls[1] - calls[0] >= 30


def test_no_retry_on_404():
    http, calls = client([FakeReply(404)])
    with pytest.raises(FetchError) as err:
        http.get("https://a.example/x")
    assert err.value.status == 404 and len(calls) == 1


def test_repeated_challenges_stop_the_whole_platform():
    http, calls = client([FakeReply(429, {"cf-mitigated": "challenge"}) for _ in range(9)])
    with pytest.raises(LaneStopped):
        http.get("https://a.wd1.myworkdayjobs.com/x")
    with pytest.raises(LaneStopped):
        http.get("https://b.wd5.myworkdayjobs.com/y")
    assert len(calls) == 3 and calls[1] - calls[0] >= 45


def test_workday_tenants_share_one_queue():
    http, calls = client([FakeReply(200) for _ in range(3)])
    for tenant in "abc":
        http.get(f"https://{tenant}.wd1.myworkdayjobs.com/x")
    assert calls == [0, 3, 6]
