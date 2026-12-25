"""News for the interview dossier. No network: every company, answer and address is made up here."""
from datetime import datetime, timezone
from html import escape

import pytest
import requests

from radar.sara import news

NOW = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)
KEY = "tvly-made-up-key"


class Reply:
    def __init__(self, value=None, status=200, content=b""):
        self.status_code, self.content, self._value = status, content, value

    def json(self):
        if self._value is None:
            raise ValueError("not JSON")
        return self._value


def rss(*rows):
    body = "".join(f"<item><title>{escape(title)} - Chip Daily</title><link>{escape(url)}</link><pubDate>{date}</pubDate>"
                   f"<description>{escape(text)}</description><source url='https://chipdaily.example'>Chip Daily</source></item>" for title, url, date, text in rows)
    return Reply(content=f"<?xml version='1.0' encoding='UTF-8'?><rss><channel>{body}</channel></rss>".encode())


def row(title, url="https://chipdaily.example/a", date="Tue, 01 Dec 2026 10:00:00 GMT", text=""):
    return title, url, date, text


def hit(title, url="https://blog.example/a", date="2026-11-01T10:00:00Z", **more):
    return {"title": title, "url": url, "created_at": date, "objectID": "42", **more}


def page(title, url, date="Tue, 01 Dec 2026 10:00:00 GMT", content=""):
    return {"title": title, "url": url, "published_date": date, "content": content}


@pytest.fixture
def web():
    """Fake get and post. Set an answer to a Reply or an exception."""
    class Web:
        google, hn, tavily, interview = rss(), Reply({"hits": []}), Reply({"results": []}), Reply({"results": []})

        def __init__(self):
            self.calls = []

        def _answer(self, value):
            if isinstance(value, Exception):
                raise value
            return value

        def get(self, url, **kw):
            self.calls.append(("GET", url, kw))
            return self._answer(self.google if "news.google.com" in url else self.hn)

        def post(self, url, **kw):
            self.calls.append(("POST", url, kw))
            return self._answer(self.interview if "interview" in kw["json"]["query"] else self.tavily)

        def fetch(self, company="Acme (US)", key="", track="fpga"):
            return news.fetch(company, "RTL Engineer", track, key=key, now=NOW, get=self.get, post=self.post)
    return Web()


def test_without_a_key_only_the_free_sources_are_used(web):
    web.google = rss(row("Acme tapes out a new chip"))
    web.hn = Reply({"hits": [hit("Verifying RTL at Acme", url=None)]})
    items, note = web.fetch()
    assert [(m, u) for m, u, _ in web.calls] == [("GET", news.GOOGLE), ("GET", news.HN)]
    assert items == [
        {"id": "n1", "kind": "news", "title": "Acme tapes out a new chip", "url": "https://chipdaily.example/a", "date": "2026-12-01", "source": "Chip Daily", "snippet": ""},
        {"id": "n2", "kind": "news", "title": "Verifying RTL at Acme", "url": "https://news.ycombinator.com/item?id=42", "date": "2026-11-01",
         "source": "news.ycombinator.com", "snippet": ""}]
    assert note == "TAVILY_API_KEY is not set, so Google News and Hacker News were used: 2 items."
    assert '"Acme"' in web.calls[0][2]["params"]["q"] and "(US)" not in web.calls[0][2]["params"]["q"]


def test_tavily_gives_news_then_interview_items(web):
    web.tavily = Reply({"results": [page("Acme blog on timing closure", "https://acme.example/blog/acme-on-timing-closure", None),
                                    page("Acme ships FPGA toolkit", "https://acme.example/blog/acme-ships-fpga-toolkit"),
                                    page("Acme opens a chip lab", "https://acme.example/blog/acme-opens-chip-lab", "Sun, 01 Mar 2026 10:00:00 GMT")]})
    web.interview = Reply({"results": [page("Acme RTL interview questions", "https://prep.example/acme", None), page("RTL basics", "https://prep.example/b")]})
    items, note = web.fetch(key=KEY)
    assert [(i["id"], i["kind"], i["date"]) for i in items] == [("n1", "news", "2026-12-01"), ("n2", "news", "2026-03-01"), ("n3", "news", None), ("n4", "interview", None)]
    assert note == "Tavily: 4 items."
    assert [m for m, _, _ in web.calls] == ["POST", "POST"]


@pytest.mark.parametrize("answer, reason", [
    (Reply(status=432), "Tavily failed (HTTP 432)"),
    (requests.ConnectTimeout(f"https://api.tavily.com/search?key={KEY}"), "Tavily failed (ConnectTimeout)"),
    (Reply(None), "Tavily failed (unreadable answer)"),
    (Reply({"results": "none"}), "Tavily failed (unreadable answer)"),
    (Reply({"results": []}), "Tavily found no usable news")])
def test_tavily_trouble_falls_back_and_never_shows_the_key(web, answer, reason):
    web.tavily = answer
    web.google = rss(row("Acme tapes out a new chip"))
    items, note = web.fetch(key=KEY)
    assert len(items) == 1
    assert note == f"{reason}, so Google News and Hacker News were used: 1 item."
    assert KEY not in note and "http" not in note
    for _, url, kw in web.calls:
        assert KEY not in url + str(kw.get("params")) + str(kw.get("json"))


@pytest.mark.parametrize("broken", [Reply(status=503), requests.ConnectionError("https://x.example/?q=1"), Reply(content=b"<rss>"),
                                    Reply(content=b"<!DOCTYPE rss><rss/>"), Reply(content=b"x" * (news.MAX_XML + 1))])
def test_google_failing_keeps_hacker_news(web, broken):
    web.google = broken
    web.hn = Reply({"hits": [hit("Acme open sources its compiler")]})
    items, note = web.fetch()
    assert [i["title"] for i in items] == ["Acme open sources its compiler"]
    assert "Google News failed" in note and "x.example" not in note


def test_hacker_news_failing_keeps_google(web):
    web.google, web.hn = rss(row("Acme tapes out a new chip")), Reply(None)
    items, note = web.fetch()
    assert len(items) == 1 and "Hacker News failed: unreadable answer" in note


def test_nothing_relevant_gives_no_items(web):
    web.google = rss(row("Acmeville opens a park"), row("Rival tapes out a chip"))
    assert web.fetch() == ([], "TAVILY_API_KEY is not set, so Google News and Hacker News were used: 0 items.")


def test_html_is_stripped_and_long_text_is_cut(web):
    web.hn = Reply({"hits": [hit("Acme &amp; the <b>FPGA</b>", story_text="<p>Hello <a href='https://x.example'>there</a></p>" + "word " * 300)]})
    item = web.fetch()[0][0]
    assert item["title"] == "Acme & the FPGA"
    assert item["snippet"].startswith("Hello there word") and len(item["snippet"]) <= 600


@pytest.mark.parametrize("bad", [
    row("Acme chip from long ago", date="Mon, 01 Dec 2025 10:00:00 GMT"), row("Acme shares fall 4%"), row("Fund buys 1,200 shares of Acme"),
    row("Acme price target raised"), row("Fund takes stake in Acme"), row("Acme stock rises"), row("FPGA Engineer Jobs at Acme"), row("Acme is hiring"),
    row("Acme RTL Engineer", url="https://www.linkedin.com/x"), row("Acme script", url="javascript:alert(1)"), row("Acme file", url="ftp://acme.example/x"),
    row("Acme broken address", url="http://[")])
def test_unwanted_items_are_dropped(web, bad):
    web.google = rss(bad)
    assert web.fetch()[0] == []


@pytest.mark.parametrize("title", ["Acme shares its FPGA roadmap", "Acme cuts 200 jobs"])
def test_ordinary_news_with_a_suspicious_word_stays(web, title):
    web.google = rss(row(title))
    assert len(web.fetch()[0]) == 1


def test_duplicates_and_retold_events_appear_once(web):
    web.google = rss(row("Acme tapes out a new chip", "https://a.example/1"), row("Acme tapes out a new chip!", "https://b.example/2"),
                     row("Acme adds a lab", "https://c.example/3?utm_source=x"), row("Lab news from Acme", "https://www.c.example/3"),
                     row("Acme raises $50M", "https://d.example/4"), row("Chip maker Acme closes Series B funding", "https://e.example/5"))
    assert len(web.fetch()[0]) == 3


def test_engineering_items_win_the_eight_places_and_come_newest_first(web):
    topics = ["compiler", "verilog", "chiplet", "silicon", "benchmark", "RTL", "processor", "accelerator"]
    general = [row(f"Acme {word}", f"https://a.example/{word}", "Fri, 18 Dec 2026 10:00:00 GMT") for word in ("picnic", "award", "mural")]
    web.google = rss(*general, *(row(f"Acme {word}", f"https://a.example/{word}", f"{n:02d} Nov 2026 10:00:00 GMT") for n, word in enumerate(topics, 1)))
    items = web.fetch()[0]
    assert [i["title"] for i in items] == [f"Acme {word}" for word in reversed(topics)]
    assert [i["id"] for i in items] == [f"n{n}" for n in range(1, 9)]


def test_a_missing_company_sends_nothing(web):
    assert web.fetch(company=" ")[0] == [] and web.calls == []


def test_a_thin_tavily_answer_is_topped_up_and_the_companys_index_pages_do_not_count(web):
    web.tavily = Reply({"results": [page("Acme ships FPGA toolkit", "https://acme.example/blog/acme-ships-fpga-toolkit"), page("Acme engineering blog", "https://acme.example/blog"),
                                  page("Acme Austin office", "https://acme.example/join-us/locations/our-austin-office")]})
    items, note = web.fetch(key=KEY)
    assert "https://acme.example/blog" not in [i["url"] for i in items] and not any("join-us" in i["url"] for i in items)
    assert "Acme ships FPGA toolkit" in [i["title"] for i in items] and "found only 1, so Google News and Hacker News were added" in note


def test_a_link_cannot_pretend_to_lead_elsewhere(web):
    web.tavily = Reply({"results": [page("Acme opens a chip lab", "https://bank.example:x@acme.example/blog/acme-opens-chip-lab")]})
    assert [i["url"] for i in web.fetch(key=KEY)[0]] == ["https://acme.example/blog/acme-opens-chip-lab"]
