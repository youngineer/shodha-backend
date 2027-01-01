"""A source that cannot be read must look like one, and its jobs must reach the reader in the end, once."""
import json
from datetime import timedelta

import pytest

from radar import alerts, message, notify, pipeline
from radar.sources.listing import Listing
from radar.util import iso
from tests.test_pipeline import BOARDS, GOOD, NOW, SETTINGS, days_later, published, raw, world  # noqa: F401


class Reply:
    status_code = 200

    def json(self):
        return {}


@pytest.fixture(autouse=True)
def start(monkeypatch):
    monkeypatch.setattr(pipeline, "now_utc", lambda: NOW)


@pytest.fixture
def telegram(monkeypatch):
    """Alerts arrive in a list. Set down[0] to make Telegram refuse."""
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:abcdef")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "987654321")
    sent, down, real = [], [False], notify._send

    def post(url, json, timeout):
        if down[0]:
            raise notify.requests.ConnectionError
        sent.append(json["text"])
        return Reply()
    monkeypatch.setattr(notify, "_send", lambda texts, token, chat, timeout, pause, _post, _sleep, *silent: real(texts, token, chat, timeout, 0, post, lambda s: None, *silent))
    monkeypatch.setattr(notify.telegram, "__defaults__", (None, None, lambda settings: {}, None))
    monkeypatch.setattr(notify.send_text, "__defaults__", (5, None, None, False))
    return sent, down


def health(root, cid="greenhouse-good"):
    return json.loads((root / "data" / "health.json").read_text())["sources"][cid]


def saved(root):
    return json.loads((root / "data" / "jobs" / "greenhouse-good.json").read_text())["jobs"]


def times(sent, number):
    return sum(text.count(f'href="https://x.example/{number}"') for text in sent if "without an application" not in text and "Top of your list" not in text and "to apply to next" not in text)


def test_a_failed_check_is_never_reported_as_zero_jobs(world, monkeypatch, capsys):  # noqa: F811
    feed, root = world
    pipeline.run()
    assert "Bad (greenhouse): not checked yet" in capsys.readouterr().out
    assert health(root, "greenhouse-bad")["open_jobs"] is None
    del feed["good"]
    days_later(monkeypatch, 3)
    pipeline.run()
    entry = health(root)
    assert (entry["status"], entry["open_jobs"], entry["last_success"], entry["stale"]) == ("failed", 1, iso(NOW), True)
    job = published(root)["greenhouse-good:1"]
    assert job["for_me"] and job["stale_since"] == iso(NOW)
    assert "1 open jobs known, last complete check" in capsys.readouterr().out


@pytest.mark.parametrize("listing", [
    [],  # suddenly nothing
    Listing([raw("2")], True, reported=40),  # the site itself says there are more
    Listing([raw("2")], False, recent_only=True, partial=True),
])
def test_a_doubtful_list_closes_nothing(world, monkeypatch, listing):  # noqa: F811
    feed, root = world
    pipeline.run()
    monkeypatch.setattr(pipeline.ADAPTERS["greenhouse"], "fetch", staticmethod(lambda *a: listing if isinstance(listing, Listing) else (listing, True)))
    for day in (1, 2, 3, 4):
        days_later(monkeypatch, day)
        pipeline.run()
    job = saved(root)["1"]
    assert not job["closed_at"] and not job["missing_days"]
    assert health(root)["status"] == "partial" and health(root)["last_success"] == iso(NOW)


def test_a_drop_that_lasts_is_believed_in_the_end(world, monkeypatch):  # noqa: F811
    feed, root = world
    pipeline.run()
    feed["good"] = []
    for day in range(1, 13):
        days_later(monkeypatch, day)
        pipeline.run()
    assert saved(root)["1"]["closed_at"]


def test_jobs_posted_during_an_outage_are_sent_once_after_it(world, monkeypatch, telegram):  # noqa: F811
    feed, root = world
    sent, _ = telegram
    pipeline.run()  # the first run never sends
    before = feed.pop("good")
    for day in (1, 2):
        days_later(monkeypatch, day)
        pipeline.run()
    backlog = [raw(str(n), title=f"FPGA Engineer {n}") for n in range(100, 130)]
    feed["good"] = before + backlog
    for hour in range(6):  # more than one run may send
        monkeypatch.setattr(pipeline, "now_utc", lambda h=hour: NOW + timedelta(days=3, hours=6 * h))
        pipeline.run()
    assert [times(sent, n) for n in range(100, 130)] == [1] * 30
    assert times(sent, 1) == 0


def test_a_telegram_outage_only_delays_new_jobs(world, monkeypatch, telegram):  # noqa: F811
    feed, _ = world
    sent, down = telegram
    pipeline.run()
    feed["good"] = [raw("1"), raw("2", title="FPGA Designer")]
    down[0] = True
    days_later(monkeypatch, 1)
    pipeline.run()
    assert sent == []
    down[0] = False
    for day in (2, 3):
        days_later(monkeypatch, day)
        pipeline.run()
    assert times(sent, 2) == 1


def test_a_job_seen_through_another_source_is_not_sent_again(tmp_path):
    storage = pipeline.JsonStorage(tmp_path / "data", tmp_path / "cache")
    job = {"id": "jsearch:9", "for_me": True, "first_seen": iso(NOW)}
    box = alerts.Outbox(storage, [job], NOW)
    assert box.pending() == [job]
    box.mark([job])
    box.save()
    employer = {"id": "workday-kla-search:R1", "also": ["jsearch:9"], "for_me": True, "first_seen": iso(NOW)}
    assert alerts.Outbox(storage, [employer], NOW).pending() == []


def test_quiet_sources_are_warned_about_in_one_message(world, monkeypatch, telegram):  # noqa: F811
    feed, _ = world
    sent, _ = telegram
    pipeline.run()
    del feed["good"]
    warnings = lambda: [t for t in sent if "without a complete check" in t]  # noqa: E731
    days_later(monkeypatch, 1)
    pipeline.run()
    assert warnings() == []
    for day in (3, 4):
        days_later(monkeypatch, day)
        pipeline.run()
    text, = warnings()
    assert "2 sources without a complete check for 48 hours" in text and "Good (last checked" in text and "Bad (never checked)" in text


def test_a_long_warning_fits_in_one_message():
    stale = {str(n): {"name": f"Company with a long name {n}", "source": "workday" if n % 2 else "ashby"} for n in range(900)}
    text = alerts.stale_message(stale, 48)
    assert message.length(text) <= message.LIMIT and "900 sources" in text and "more" in text


@pytest.fixture
def warn(tmp_path):
    """Flag and warn `after` some time on sources last read at NOW. Returns the note and the messages of that call."""
    storage = pipeline.JsonStorage(tmp_path / "data", tmp_path / "cache")

    def call(sources, problem="", **after):
        sent, now = [], NOW + timedelta(**after)
        note = alerts.warn_stale(storage, alerts.flag_stale(sources, SETTINGS, now), SETTINGS, now, send=lambda text, settings: sent.append(text) or problem)
        return note, sent
    call.storage = storage
    return call


def source(name, kind="workday", **read_after):
    return {"name": name, "source": kind, "last_success": iso(NOW + timedelta(**read_after))}


def local_line(count):
    return f"Workday sources are due for a local run: {count} not checked in full for 5 days. Run bin/workday on your computer when it suits you."


def test_workday_goes_stale_after_five_days_and_others_after_48_hours():
    sources = {"w": source("Altera"), "g": source("Good", "greenhouse")}
    stale = lambda **after: set(alerts.flag_stale(sources, SETTINGS, NOW + timedelta(**after)))  # noqa: E731
    assert stale(hours=48) == set()
    assert stale(hours=49) == {"g"}
    assert stale(days=5) == {"g"}
    assert stale(days=5, hours=1) == {"g", "w"} and sources["w"]["stale"]


def test_workday_sources_share_one_line_without_names(warn):
    assert warn({"a": source("Altera"), "s": source("SiFive")}, days=6) == ("2 Workday sources due for a local run", [local_line(2)])


def test_more_workday_sources_do_not_repeat_the_line_before_the_reminder(warn):
    sources = {"a": source("Altera"), "s": source("SiFive", days=1)}
    assert warn(sources, days=5, hours=1)[1] == [local_line(1)]
    assert warn(sources, days=6, hours=1) == ("2 Workday sources due for a local run", [])
    assert warn(sources, days=12, hours=2)[1] == [local_line(2)]


def test_both_warnings_share_a_message_but_not_a_clock(warn):
    sources = {"a": source("Altera"), "g": source("Good", "greenhouse")}
    note, (text,) = warn(sources, days=6)
    assert note == "1 sources without a recent check, 1 Workday source due for a local run"
    assert text.startswith("<b>1 source without a complete check for 48 hours</b>") and text.endswith("\n\n" + local_line(1))
    assert "Good" in text and "Altera" not in text
    sources["b"] = source("Bad", "greenhouse")
    text, = warn(sources, days=7)[1]
    assert "2 sources" in text and "Workday" not in text
    text, = warn(sources, days=13, hours=1)[1]  # 7 days after the line, 6 after the list
    assert text == local_line(1)


def test_the_line_can_come_back_after_a_local_run(warn):
    warned = lambda: warn.storage.load_doc("stale_alerts")["warned"]  # noqa: E731
    warn.storage.save_doc("stale_alerts", {"warned": {"a": iso(NOW)}})  # stored by an older version
    assert warn({"a": source("Altera")}, days=6)[1] == [local_line(1)]
    assert set(warned()) == {"workday-local"}
    assert warn({"a": source("Altera", days=6)}, days=7) == ("", []) and warned() == {}
    assert warn({"a": source("Altera", days=6)}, days=11, hours=1)[1] == [local_line(1)]


def test_a_line_that_did_not_arrive_is_tried_again(warn):
    sources = {"a": source("Altera")}
    assert warn(sources, "offline", days=6)[0] == "1 Workday source due for a local run, but the warning was not sent: offline"
    assert warn(sources, days=6, hours=1)[1] == [local_line(1)]


def test_only_a_missing_page_is_proof_that_a_job_is_gone(world, monkeypatch):  # noqa: F811
    _, root = world
    pipeline.run()
    store = pipeline.CompanyStore(pipeline.open_storage(pipeline.DATA, pipeline.CACHE), "greenhouse-good")
    store.jobs["1"]["path"] = "/job/1"
    for status, missing in ((403, 0), (500, 0), (404, 1)):
        def describe(*a, status=status):
            raise pipeline.FetchError("no", status)
        monkeypatch.setattr(pipeline.ADAPTERS["greenhouse"], "describe", staticmethod(describe), raising=False)
        pipeline._handle_missing(GOOD, store, {}, False, None, {**SETTINGS, "greenhouse": {"max_missing_checks_per_company": 5}}, NOW)
        assert len(store.jobs["1"]["missing_days"]) == missing


def hn(n, **kw):
    return {"id": f"hackernews:{n}", "source": "hackernews", "company": f"Company {n}", "title": "Engineer", "url": f"https://news.ycombinator.com/item?id={n}", "for_me": True, **kw}


def test_jobs_that_a_wrong_merge_hid_are_no_news_but_later_ones_are(tmp_path):
    storage = pipeline.JsonStorage(tmp_path / "data", tmp_path / "cache")
    before, last, later = iso(NOW - timedelta(days=2)), iso(NOW), NOW + timedelta(hours=6)
    storage.save_doc("state", {"last_run_at": last})
    storage.save_doc("alerts", {"seen": {"greenhouse-x:1": "2026-12-23"}})
    waiting = {**hn(5, first_seen=before), "url": "https://x.example/jobs/5"}  # did not fit in the messages of an earlier run
    jobs = [hn(1, first_seen=before), hn(2, first_seen=before), hn(3, first_seen=last), hn(4, first_seen=iso(later)), waiting]
    ids = lambda box: [j["id"] for j in box.pending()]  # noqa: E731
    due = ["hackernews:1", "hackernews:4", "hackernews:5"]  # the first was on the page all along
    box = alerts.Outbox(storage, jobs, later)
    assert ids(box) == due
    assert ids(alerts.Outbox(storage, jobs, later)) == due  # the run stopped before it saved
    box.save()
    assert ids(alerts.Outbox(storage, jobs, later)) == due  # the merge is repeated
    storage.save_doc("state", {"last_run_at": iso(later)})
    assert ids(alerts.Outbox(storage, jobs, later + timedelta(hours=6))) == due  # once only: what still waits is sent
