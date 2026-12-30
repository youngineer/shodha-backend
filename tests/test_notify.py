import html
import re
from datetime import timedelta

import pytest
import requests

from radar import marks, message, notify, pipeline
from radar.util import iso, load_config, now_utc, redact
from tests.test_pipeline import raw, world  # noqa: F401

SETTINGS = load_config("settings.json")
NOW = now_utc()
EM_DASH = "\u2014"
OLD = {"pick": "x:old", "since": iso(NOW - timedelta(days=3)), "sent": iso(NOW - timedelta(hours=30))}


def job(n=1, **kw):
    return {"id": f"x:{n}", "title": f"FPGA Engineer {n}", "company": "Acme", "city": "Singapore", "country": "Singapore", "region": "APAC", "track": "FPGA/RTL",
            "min_years": 1, "visa": "Not stated", "url": f"https://x.example/{n}", "score": 80, "for_me": True, **kw}


def soft(n, **kw):
    return job(n, **{"title": f"Software Engineer {n}", "track": "Software", **kw})


class Reply:
    def __init__(self, status=200, body=None):
        self.status_code, self.body = status, body or {}

    def json(self):
        return self.body


class Store:
    def __init__(self, doc=None):
        self.doc, self.saved = doc or {}, []

    def load_doc(self, name):
        assert name == "telegram"
        return self.doc

    def save_doc(self, name, value):
        self.saved.append((name, value))


@pytest.fixture
def alert(monkeypatch):
    """Sends into a list. Returns (health entry, request bodies, storage, waits)."""
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:abcdef")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "987654321")
    monkeypatch.delenv("SITE_URL", raising=False)

    def run(fresh=(), others=(), marked=None, doc=None, replies=(), settings=SETTINGS, first_run=False):
        store, sent, waits, replies = Store(doc), [], [], iter(replies)

        def post(url, json, timeout):
            sent.append(json)
            answer = next(replies, Reply())
            if isinstance(answer, Exception):
                raise answer
            return answer

        def read_marks(_):
            if isinstance(marked, Exception):
                raise marked
            return marked or {}
        got = notify.telegram(list(fresh), [*fresh, *others], settings, first_run, 5, store, NOW, post, waits.append, read_marks)
        check(sent)
        return got, sent, store, waits
    return run


def check(sent):
    """What has to be true of every message."""
    for n, body in enumerate(sent):
        text = body["text"]
        assert message.length(text) <= 4096
        assert EM_DASH not in text and not any(ord(ch) >= 0x1F000 for ch in text)
        assert re.sub(r'</?b>|<a href="https?://[^"<>\s]+">|</a>', "", text).count("<") == 0
        assert text.count("<a ") == text.count("</a>") and text.count("<b>") == text.count("</b>")
        assert body["parse_mode"] == "HTML" and body["link_preview_options"] == {"is_disabled": True}
    assert "".join({b["text"]: 0 for b in sent}).count("!") <= 1  # a repeated text is the same message sent again


def texts(sent):
    return [html.unescape(re.sub(r"<[^>]*>", "", b["text"])) for b in sent]


UNREADABLE = marks.MarksError("LOGIN_PASSWORD is not set")


# Grouping and the opening

def test_a_small_run_is_one_message_with_both_tracks(alert):
    _, sent, _, _ = alert([job(1), job(2, track="Embedded/Firmware"), soft(3)], marked=UNREADABLE)
    text, = texts(sent)
    assert text.index("FPGA and hardware\n") < text.index("FPGA Engineer 1") < text.index("FPGA Engineer 2") < text.index("\nSoftware\n") < text.index("Software Engineer 3")
    assert "wo new FPGA and hardware roles" in text and "Software adds one more, in Singapore." in text


@pytest.mark.parametrize("fresh, quiet, other", [([job(1)], r"(Nothing new in software|Software was quiet) this time", "Software Engineer"),
                                                 ([soft(1)], r"(Nothing new for FPGA or hardware|FPGA and hardware were quiet) this time", "FPGA Engineer")])
def test_the_opening_says_when_a_track_has_nothing(alert, fresh, quiet, other):
    text, = texts(alert(fresh, marked=UNREADABLE)[1])
    assert re.search(quiet, text) and other not in text


def test_the_opening_only_uses_real_numbers():
    plain = {"region": "Other", "country": "Germany", "city": "Berlin"}
    assert "Asia-Pacific" not in message.opening([job(1, **plain)], None, "s") and "visa" not in message.opening([job(1, **plain)], None, "s")
    assert "It is in Singapore and offers visa support." in message.opening([job(1, visa="Yes")], None, "s")
    assert "and both are in Singapore." in message.opening([job(1), job(2)], None, "s")
    assert "one is in Tokyo and has its pay on the page" in message.opening([job(1, **plain), job(2, city="Tokyo", salary_raw="JPY 6M")], None, "s")
    long = message.opening([soft(n, **({} if n < 2 else plain)) for n in range(9)], None, "s")
    assert "nine new software roles" in long.lower() and "two are in Asia-Pacific" in long
    assert "12 new software roles" in message.opening([soft(n) for n in range(12)], None, "s")


def test_an_asic_job_is_not_called_fpga():
    assert "one new hardware role" in message.opening([job(1, title="ASIC Engineer", track="ASIC/Verification")], None, "s").lower()
    assert "one new fpga/rtl role" in message.opening([job(1, title="Digital IC Design Engineer")], None, "s").lower()


def test_openings_vary_between_runs_and_repeat_for_the_same_run():
    said = {seed: message.opening([job(1), job(2)], None, seed) for seed in map(str, range(20))}
    assert len(set(said.values())) >= 6
    assert said["3"] == message.opening([job(1), job(2)], None, "3")


# Batches

def test_a_long_run_is_capped_and_fair(alert):
    got, sent, _, waits = alert([soft(n) for n in range(30)] + [job(90), job(91)], [job(99, score=95)])
    said = texts(sent)
    assert len(sent) == 4 and "FPGA Engineer 90" in said[0] and "FPGA Engineer 91" in said[0] and "Software Engineer" not in said[0]
    assert [t.count("Software Engineer") for t in said] == [0, 5, 5, 0]
    assert "on the page" not in said[1] and "And 20 more software roles on the page." in said[2] and "/#jobs\"" in sent[2]["text"]
    assert "FPGA Engineer 99" in said[3]
    assert got == {"status": "ok", "note": "sent 4 messages for 12 new jobs and the top pick. 20 more wait for the next run"}
    assert waits == [1.1] * 3


def test_only_the_first_message_buzzes(alert):
    _, sent, _, _ = alert([soft(n) for n in range(30)], [job(99)])
    assert [b["disable_notification"] for b in sent] == [False, True, True]


def test_the_cap_holds_even_when_it_is_smaller_than_the_tracks(alert):
    tight = {**SETTINGS, "telegram": {**SETTINGS["telegram"], "messages_per_run": 2}}
    _, sent, _, _ = alert([soft(n) for n in range(9)] + [job(n) for n in range(20, 29)], [job(99, score=99)], settings=tight)
    said = texts(sent)
    assert len(sent) == 2 and said[0].count("Software Engineer") == 2 and said[0].count("FPGA Engineer") == 2
    assert "And 7 more hardware roles" in said[0] and "And 7 more software roles" in said[0]


LONG = {"title": "FPGA & <RTL> \u00e9 " * 40, "company": "A&B " * 60, "city": "Llanfair " * 30, "salary_raw": "SGD 100,000 - 200,000 " * 9, "salary_usd_annual_est": 120000, "value_tier": "Best",
        "value_points": 40, "living_place": "Llanfair " * 20, "visa_path": "likely", "visa_route": "Employment Pass " * 9, "summary": "Build & test " * 60, "fit_reason": "Needs <VHDL> " * 60, "work_mode": "Remote",
        "remote_scope": "Country-Restricted", "countries": ["a", "b", "c"], "years_by_degree": {"bachelor": 2, "master": 1}}


@pytest.mark.parametrize("limit", [4096, 1700])
def test_long_jobs_are_split_between_messages_and_never_inside_a_job(alert, monkeypatch, limit):
    monkeypatch.setattr(message, "LIMIT", limit)
    jobs = [job(n, **LONG) for n in range(5)]
    _, sent, _, _ = alert(jobs, marked=UNREADABLE)  # check() looks at length and tags
    assert len(sent) == 2
    whole = message.job_block(jobs[0]).split("\n", 1)[1]
    listed = sum(b["text"].count(whole) for b in sent)
    left = re.search(r"And (\d+) more", sent[-1]["text"])
    assert listed == sum(b["text"].count("https://x.example/") for b in sent) and listed + int(left[1] if left else 0) == 5
    assert all(message.length(b["text"]) <= limit for b in sent)


def test_length_is_counted_the_way_telegram_does():
    assert message.length('<a href="https://x.example/long">a&amp;b</a>') == 3
    assert message.length("\U0001d54f") == 2


# Safety

def test_a_hostile_posting_cannot_inject_anything():
    bad = job(1, title='<a href="https://evil.example">Click</a> & \u202ewin\U0001f680 now' + EM_DASH + "ok", company="<b>X</b>", url="javascript:alert(1)")
    text = message.job_block(bad)
    assert "<a" not in text and "<b>" not in text and "javascript" not in text
    assert "&lt;a href=&quot;https://evil.example&quot;&gt;Click&lt;/a&gt; &amp; win now-ok" in text
    for url in ("data:text/html,x", "https://", "https://x.example/a b", "http://[bad", None, "tg://resolve?domain=x"):
        assert message.link(url, "t") == "t"
    assert message.link('https://x.example/?a=1&b="><b>', "t") == '<a href="https://x.example/?a=1&amp;b=&quot;&gt;&lt;b&gt;">t</a>'


# Facts of a job

def test_missing_facts_are_left_out():
    bare = {"title": "T", "company": "C", "city": None, "country": None, "min_years": None, "url": "https://x.example/1", "score": 1}
    assert message.job_block(bare) == '<a href="https://x.example/1">T</a>\nC'
    assert message.job_block({**bare, "visa": "Not stated", "work_mode": "Unspecified", "salary_raw": None, "salary_usd_annual_est": None, "region": "APAC"}).endswith("\nC · Asia-Pacific")
    assert message.pick_message({**bare, "id": "x:1"}, SETTINGS, NOW, "s")


def test_pay_is_the_postings_own_words_with_dollars_only_when_needed():
    pay = lambda **kw: message._pay(job(1, **kw))  # noqa: E731
    assert pay(salary_raw="$90K - $120K", salary_currency="USD", salary_period="yearly", salary_usd_annual_est=105000) == "$90K - $120K"
    assert pay(salary_raw="SGD 105K - SGD 207K • Offers Equity", salary_min=105000, salary_max=207000, salary_currency="SGD", salary_period="yearly",
               salary_usd_annual_est=119889) == "SGD 105K - SGD 207K (midpoint about US$120K a year), offers equity"
    assert pay(salary_raw="$50 per hour", salary_min=50, salary_max=50, salary_currency="USD", salary_period="hourly", salary_usd_annual_est=104000) == "$50 per hour (about US$104K a year)"
    assert pay(salary_raw="USD 1,925") == "USD 1,925" and pay() == ""


def test_place_mode_and_years():
    assert message._where(job(1, work_mode="Hybrid")) == "Acme · Singapore · Hybrid"
    assert message._where(job(1, city=None, country="Hong Kong", countries=["Hong Kong", "Japan"], work_mode="Remote", remote_scope="Global")) == "Acme · Hong Kong and one more country · Remote from anywhere"
    assert message._years(job(1, min_years=0)) == "open to people with no experience yet"
    assert message._years(job(1, years_by_degree={"bachelor": 3, "master": 1})) == "asks for 1+ years with a master's or 3+ years with a bachelor's"


def test_confirmed_visa_signals_and_estimates_read_differently():
    said = {path: message._visa(job(1, visa_path=path, visa_route="Employment Pass")) for path in ("confirmed", "no", "home", "likely", "below", "possible")}
    assert said["confirmed"] == "the posting offers visa support" and said["no"] == "the posting rules out visa support" and "no visa" in said["home"]
    assert said["likely"] == "the pay looks high enough for the Employment Pass (estimate)"
    assert {p for p, words in said.items() if "(estimate)" in words} == {"likely", "below", "possible"}
    assert message._visa(job(1, visa="Yes")) == said["confirmed"] and message._visa(job(1, visa="No")) == said["no"] and message._visa(job(1)) == ""
    assert "visa support" not in message.opening([job(1, visa_path="likely", visa_route="Employment Pass")], None, "s")


def test_the_living_cost_rating_needs_a_stated_pay():
    rated = {"value_tier": "High", "value_points": 45, "living_place": "Singapore"}
    assert "Rates High against living costs in Singapore: about 45 of every 100 earned after tax stay with you (estimate)" in message.job_block(job(1, salary_raw="SGD 9K", **rated))
    assert "living costs" not in message.job_block(job(1, **rated)) and "None" not in message.job_block(job(1, salary_raw="SGD 9K", value_tier="Low"))


# The pick

def test_the_pick_skips_applied_hidden_and_jobs_not_for_me():
    jobs = [job(1, score=99), job(2, score=98), job(3, score=97, for_me=False), job(4, score=60, title="Saved"), job(5, score=50)]
    assert notify.best_unapplied(jobs, {"x:1": "applied", "x:2": "hidden", "x:4": "saved"})["id"] == "x:4"
    assert notify.best_unapplied(jobs[:1], {"x:1": "applied"}) is None


def test_ties_go_to_saved_then_value_then_newest():
    newest, richer, saved = job(1), job(2, value_points=60), job(3, value_points=5)
    assert notify.best_unapplied([newest, richer, saved], {"x:3": "saved"})["id"] == "x:3"
    assert notify.best_unapplied([newest, richer, saved], {})["id"] == "x:2"
    assert notify.best_unapplied([newest, job(4)], {})["id"] == "x:1"
    assert notify.best_unapplied([job(5, value_points=None), job(6, value_points=0)], {})["id"] == "x:6"


def test_the_pick_says_why_and_how_to_change_it(alert):
    top = job("a/b (1)", score=96, visa="Yes", visa_evidence="- We sponsor <visas>.", salary_raw="SGD 90K", summary="Write RTL for radios.", fit_reason="Matches reader background.")
    _, sent, store, _ = alert(others=[top], marked={top["id"]: "saved"})
    text, = texts(sent)
    for words in ("You saved this one.", "scored 96 of 100 for you", 'The posting offers visa support: "We sponsor <visas>".', "Pay: SGD 90K", "The work: Write RTL for radios.", "Open the posting", "Mark it Applied or Hide"):
        assert words in text
    assert "reader" not in text
    assert "https://shodha.youngineer.workers.dev/#jobs/x%3Aa%2Fb%20(1)" in sent[0]["text"]
    assert store.saved == [("telegram", {"pick": top["id"], "since": iso(NOW), "sent": iso(NOW)})]


def test_a_new_pick_is_not_listed_twice(alert):
    _, sent, _, _ = alert([job(1, score=95), job(2)])
    said = texts(sent)
    assert "FPGA Engineer 1" not in said[0] and "FPGA Engineer 2" in said[0] and "its own message" in said[0]
    assert "FPGA Engineer 1" in said[1] and "New in this run." in said[1]
    _, sent, _, _ = alert([job(1, score=95)])
    assert len(sent) == 1 and "It is in Singapore, and it goes straight to the top of your list." in texts(sent)[0]


@pytest.mark.parametrize("problem, why", [(UNREADABLE, "LOGIN_PASSWORD is not set"), (RuntimeError("secret detail"), "RuntimeError")])
def test_without_the_marks_there_is_no_pick_but_the_new_jobs_go_out(alert, problem, why):
    got, sent, store, _ = alert([job(1)], [job(9, score=99)], marked=problem)
    assert len(sent) == 1 and "FPGA Engineer 9" not in sent[0]["text"] and store.saved == []
    assert got == {"status": "ok", "note": f"sent 1 message for 1 new job. No pick: {why}"}
    got, sent, _, _ = alert([], [job(9)], marked=problem)
    assert sent == [] and why in got["note"]


def test_the_pick_goes_alone_only_after_twenty_hours(alert):
    recent = {**OLD, "sent": iso(NOW - timedelta(hours=19))}
    got, sent, store, _ = alert(others=[job(9)], doc=recent, marked=AssertionError("no need to sign in"))
    assert sent == [] and store.saved == [] and got == {"status": "ok", "note": "no new matching jobs"}
    assert len(alert(others=[job(9)], doc={**OLD, "sent": iso(NOW - timedelta(hours=20))})[1]) == 1
    assert len(alert([job(1)], [job(9, score=99)], doc=recent)[1]) == 2


def test_a_pick_that_stays_keeps_its_first_day(alert):
    _, sent, store, _ = alert(others=[job("old")], doc=OLD)
    day = NOW - timedelta(days=3)
    assert f"Your top pick since {day.day} {day:%b}, and still open." in texts(sent)[0]
    assert store.saved[0][1] == {"pick": "x:old", "since": OLD["since"], "sent": iso(NOW)}
    _, sent, store, _ = alert(others=[job("other")], doc=OLD)
    assert "top pick since" not in texts(sent)[0] and store.saved[0][1]["since"] == iso(NOW)


# Sending

def test_the_doc_is_saved_only_after_telegram_took_every_message(alert):
    got, sent, store, _ = alert([soft(1)], [job(9, score=99)], replies=[Reply(), Reply(400, {"description": "Bad Request"})])
    assert len(sent) == 2 and store.saved == [] and got["status"] == "failed" and got["note"].startswith("sent 1 of 2 messages. HTTP 400")
    got, sent, store, _ = alert([soft(1)], [job(9, score=99)], replies=[requests.ConnectionError("https://api.telegram.org/bot123:abcdef/x")])
    assert got == {"status": "failed", "note": "sent 0 of 2 messages. ConnectionError"} and len(sent) == 1 and store.saved == []


def test_a_rate_limit_is_waited_out_once(alert):
    slow = lambda seconds: Reply(429, {"description": "Too Many Requests", "parameters": {"retry_after": seconds}})  # noqa: E731
    got, sent, _, waits = alert([job(1)], marked=UNREADABLE, replies=[slow(7)])
    assert got["status"] == "ok" and len(sent) == 2 and waits == [7]
    got, sent, _, waits = alert([job(1)], marked=UNREADABLE, replies=[slow(7), slow(7)])
    assert got["status"] == "failed" and len(sent) == 2 and "HTTP 429" in got["note"]
    got, sent, _, waits = alert([job(1)], marked=UNREADABLE, replies=[slow(600)])
    assert got["status"] == "failed" and len(sent) == 1 and waits == []


def test_a_mistake_while_writing_never_stops_the_run(alert):
    got, sent, _, _ = alert([job(1, min_years="two", years_by_degree=7)], marked=UNREADABLE)
    assert sent == [] and got["status"] == "failed" and "AttributeError" in got["note"]


def test_a_real_run_sends_only_what_is_new(world, monkeypatch):  # noqa: F811
    feed, root = world
    sent = []
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:abcdef")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "987654321")
    real = notify.telegram
    monkeypatch.setattr(pipeline.notify, "telegram", lambda *a, **kw: real(*a, **kw, post=lambda url, json, timeout: sent.append(json) or Reply(), sleep=lambda s: None,
                                                                      read_marks=lambda s: {"greenhouse-good:2": "applied"}))
    pipeline.run()
    assert sent == []
    monkeypatch.setattr(pipeline, "now_utc", lambda: NOW + timedelta(days=1))
    feed["good"] = [raw(), raw("2", title="RTL Design Engineer")]
    pipeline.run(use_notify=False)
    assert sent == []
    feed["good"].append(raw("3", title="Verilog Engineer"))
    monkeypatch.setattr(pipeline, "now_utc", lambda: NOW + timedelta(days=2))
    pipeline.run()
    check(sent)
    assert "Verilog Engineer" in sent[0]["text"] and "RTL Design Engineer" not in "".join(b["text"] for b in sent)
    assert (root / "data" / "telegram.json").exists()


# Signing in to the page

class Answer(Reply):
    def __init__(self, status, body=None, location="", cookies=None):
        super().__init__(status, body)
        self.headers, self.cookies = {"location": location}, cookies or {}


def sign_in(monkeypatch, login, marks_reply=None, password="a long test password"):
    monkeypatch.setenv("LOGIN_PASSWORD", password)
    monkeypatch.delenv("SITE_URL", raising=False)
    calls = []

    def ask(kind, answer):
        def send(url, **kw):
            calls.append((kind, url, kw))
            if isinstance(answer, Exception):
                raise answer
            return answer
        return send
    try:
        return marks.read({"site_url": "https://page.example/"}, ask("post", login), ask("get", marks_reply)), calls
    except marks.MarksError as exc:
        assert password not in str(exc) and "SESSION" not in str(exc)
        return str(exc), calls


SIGNED_IN = Answer(303, location="/", cookies={marks.COOKIE: "SESSION"})


def test_signing_in_reads_the_marks(monkeypatch):
    got, ((_, login, form), (_, address, asked)) = sign_in(monkeypatch, SIGNED_IN, Answer(200, {"marks": {"x:1": "applied"}}))
    assert got == {"x:1": "applied"}
    assert login == "https://page.example/login" and form["data"] == {"password": "a long test password"} and form["headers"] == {"Origin": "https://page.example"}
    assert address == "https://page.example/api/marks" and asked["cookies"] == {marks.COOKIE: "SESSION"}
    assert form["allow_redirects"] is False and asked["allow_redirects"] is False and max(form["timeout"]) <= 20


@pytest.mark.parametrize("login, marks_reply, why, calls", [
    (Answer(303, location="/login?error=wrong"), None, "LOGIN_PASSWORD is wrong", 1),
    (Answer(303, location="/login?error=wait"), None, "15 minutes", 1),
    (Answer(503), None, "HTTP 503", 1),
    (requests.ConnectTimeout("a long test password"), None, "ConnectTimeout", 1),
    (SIGNED_IN, Answer(401), "HTTP 401", 2),
    (SIGNED_IN, Answer(200, {"marks": ["x"]}), "something other than marks", 2),
])
def test_a_failed_sign_in_is_explained_and_not_repeated(monkeypatch, login, marks_reply, why, calls):
    got, made = sign_in(monkeypatch, login, marks_reply)
    assert why in got and len(made) == calls


def test_the_password_goes_only_to_an_https_address(monkeypatch):
    monkeypatch.setenv("LOGIN_PASSWORD", "a long test password")
    monkeypatch.setenv("SITE_URL", "http://page.example")
    with pytest.raises(marks.MarksError, match="https"):
        marks.read(SETTINGS, None, None)
    assert "a long test" not in redact("the password is a long test password")
    monkeypatch.delenv("LOGIN_PASSWORD")
    with pytest.raises(marks.MarksError, match="not set"):
        marks.read(SETTINGS, None, None)


def test_the_preview_sends_nothing_and_says_when_marks_are_missing():
    def unreadable(_):
        raise UNREADABLE
    store = Store()
    jobs = [{**j, "opened_at": iso(NOW)} for j in (job(1, score=90), *(soft(n) for n in range(2, 20)))]
    text = "\n".join(notify.preview(jobs, SETTINGS, store, NOW, unreadable))
    assert "LOGIN_PASSWORD is not set" in text and "AS IF NOTHING WERE MARKED" in text and "characters" in text and "[https://x.example/1]" in text
    assert store.saved == []
    assert "1 applied" in "\n".join(notify.preview(jobs, SETTINGS, store, NOW, lambda _: {"x:1": "applied"}))
