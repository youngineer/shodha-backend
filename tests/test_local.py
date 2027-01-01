"""The Workday run by hand: it can stop at any moment, keeps what it has and continues there."""
import copy
import io
import re
import signal
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from radar import lease, local, pipeline
from radar.http import Http
from radar.storage import JsonStorage
from radar.util import ROOT, iso, load_config
from tests.test_tenants import COMPANIES, NAMES, NOW, Site


@pytest.fixture
def world(tmp_path, monkeypatch, capsys):
    settings = copy.deepcopy(load_config("settings.json"))
    settings["workday"]["local_run"]["delay_seconds"] = {"myworkdayjobs.com": 0, "default": 0}
    storage = JsonStorage(tmp_path / "data", tmp_path / "cache")
    storage.name = "Postgres"
    clock, sent = [NOW], []
    files = {"companies.json": {"companies": [*COMPANIES, {"name": "Owned", "source": "greenhouse", "slug": "owned"}]}, "startups.json": {}, "settings.json": settings}
    monkeypatch.setattr(local, "load_config", lambda name: copy.deepcopy(files[name]))
    monkeypatch.setattr(pipeline, "load_config", lambda name: copy.deepcopy(files[name]))
    monkeypatch.setattr(local, "now_utc", lambda: clock[0])
    monkeypatch.setattr(pipeline.notify, "telegram", lambda fresh, *a, **kw: sent.append(fresh) or {"status": "ok", "note": "sent"})
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    def start(site, **options):
        monkeypatch.setattr(Http, "_session", lambda self, host=None: site)
        site.asked.clear()
        local.run(storage=storage, **options)
        return capsys.readouterr().out
    start.storage, start.clock, start.sent = storage, clock, sent
    start.health = lambda: {k.split("-")[1]: v for k, v in storage.load_doc("health")["sources"].items()}
    return start


class Interrupted(Site):
    """Presses Ctrl+C while the given request is under way."""

    def __init__(self, at):
        super().__init__()
        self.at = at

    def request(self, *args, **kw):
        reply = super().request(*args, **kw)
        if len(self.asked) == self.at:
            signal.raise_signal(signal.SIGINT)
        return reply


def visited(site):
    return list(dict.fromkeys(site.asked))


def test_a_full_run_reads_every_company_and_prints_one_line_each(world):
    out = world(Site())
    assert {v["status"] for v in world.health().values()} == {"ok"}
    assert "[1/6] AA" in out and re.search(r"\[6/6\] FF +1 jobs +1 new +ok", out)
    assert "Done. 6 of 6 companies visited: 6 ok. 6 new jobs saved." in out and "<p>" not in out
    assert len(world.sent) == 1
    assert "Nothing is due" in world(Site())


def test_ctrl_c_saves_and_the_next_run_continues_there(world):
    before = signal.getsignal(signal.SIGINT)
    site = Interrupted(at=5)  # robots.txt, list and text of the first company, then the list of the second
    out = world(site)
    assert visited(site) == ["aa", "bb"] and "Stopped with Ctrl+C" in out and "5 left" in out
    health = world.health()
    assert health["aa"]["status"] == "ok" and health["bb"]["status"] == "partial" and "cc" not in health
    assert not health["bb"]["last_success"] and world.storage.load_company("workday-bb-ext")["jobs"]
    assert world.sent == [] and signal.getsignal(signal.SIGINT) is before
    site = Site()
    world(site)
    assert visited(site)[0] == "bb" and set(visited(site)) == set(NAMES[1:])


def test_a_cooldown_from_the_cloud_is_ignored_unless_asked(world):
    world.storage.save_doc("workday", {"hosts": {"aa.wd1.myworkdayjobs.com": {"challenges": 3, "next_try": iso(NOW + timedelta(hours=30))}}})
    site = Site()
    out = world(site, ignore_cooldown=False)
    assert "aa" not in site.asked and "Left out because of a cooldown: 1." in out
    world(site)
    assert visited(site) == ["aa"] and not world.storage.load_doc("workday")["hosts"]["aa.wd1.myworkdayjobs.com"]["next_try"]


def test_three_challenges_in_a_row_stop_the_run_with_a_hint(world):
    site = Site(blocked=NAMES)
    out = world(site)
    assert site.asked == list(NAMES[:3]) and out.count("challenged") == 4 and local.VPN_HINT in out and "3 left" in out
    site = Site(blocked={"dd", "ee", "bb"})
    assert local.VPN_HINT not in world(site)


def test_limit_and_only(world):
    site = Site()
    world(site, limit=2)
    assert visited(site) == ["aa", "bb"]
    world(site, limit=2)
    assert visited(site) == ["cc", "dd"]
    world(site, only=["AA"])
    assert visited(site) == ["aa"]
    with pytest.raises(SystemExit, match="main run, not from Workday"):
        world(site, only=["owned"])
    with pytest.raises(SystemExit, match="No Workday employer is called zz"):
        world(site, only=["zz"])


def test_without_telegram_the_jobs_stay_unsent(world):
    out = world(Site(), limit=1, notify=False)
    assert world.sent == [] and "nothing sent" in out
    assert not world.storage.load_doc("alerts")


def test_jobs_are_listed_once_when_the_model_saved_nothing(world, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-123")
    monkeypatch.setattr(pipeline.enrich, "run", lambda *a: ({}, "no answer"))
    listed, open_jobs = [], pipeline.open_jobs
    monkeypatch.setattr(pipeline, "open_jobs", lambda *a: listed.append(1) or open_jobs(*a))
    assert "Gemini: no answer." in world(Site(), limit=1)
    assert len(listed) == 1 and len(world.sent) == 1


def test_a_reminder_that_was_sent_is_not_forgotten_by_a_local_run(world):
    world.storage.save_doc("stale_alerts", {"warned": {"workday-local": iso(NOW)}})
    world(Site(), limit=1)
    assert world.storage.load_doc("stale_alerts")["warned"] == {"workday-local": iso(NOW)}


def test_it_needs_the_shared_database(world):
    world.storage.name = "JSON files"
    with pytest.raises(SystemExit, match="DB_SERVICE_URI"):
        world(Site())


def test_a_waiting_main_run_gets_the_database(tmp_path):
    storage, seen = JsonStorage(tmp_path / "data", tmp_path / "cache"), []
    with lease.only_run(storage, 0, print, gives_way=True) as needed:
        assert not needed()
        with pytest.raises(lease.Busy):  # a second run by hand does not push the first one out
            with lease.only_run(storage, 1, print, lambda s: None, gives_way=True):
                pass
        assert not needed()
        with pytest.raises(lease.Busy):
            with lease.only_run(storage, 1, print, lambda s: seen.append(needed())):
                pass
    assert seen == [True]
    with pytest.raises(lease.Busy):  # the main run is still in the queue, so it goes first
        with lease.only_run(storage, 0, print, gives_way=True):
            pass


def test_the_run_ends_when_the_database_is_needed():
    now = [0]
    session = local.Session(lambda: True, clock=lambda: now[0])
    assert not session.halted()
    now[0] = local.LEASE_CHECK_SECONDS
    assert session.halted() and session.reason == "needed"


def test_a_second_ctrl_c_stops_at_once():
    session = local.Session()
    session.interrupt()
    session.nap(60)
    with pytest.raises(KeyboardInterrupt):
        session.interrupt()


def test_a_terminal_line_is_rewritten_in_place():
    class Terminal(io.StringIO):
        def isatty(self):
            return True
    out = Terminal()
    screen = local.Screen(12, 6, out)
    screen.begin(3, "SiFive")
    screen.end("partial", {"open_jobs": 13, "new_jobs": 2, "seconds": 41.2, "note": "why"})
    assert out.getvalue().endswith("\r\033[K[ 3/12] SiFive    13 jobs    2 new  partial    41s  why\n")


def test_the_time_of_the_next_main_run_matches_the_workflow():
    cron = re.search(r'cron: "(\d+) \*/(\d+) \* \* \*"', (ROOT / ".github/workflows/radar.yml").read_text())
    assert (int(cron[1]), int(cron[2])) == (local.MAIN_RUN_MINUTE, local.MAIN_RUN_HOURS)
    at = lambda h, m: datetime(2026, 12, 31, h, m, tzinfo=timezone.utc)  # noqa: E731
    assert local.next_main_run(at(6, 16)) == at(6, 17) and local.next_main_run(at(6, 17)) == at(12, 17)
    assert local.next_main_run(at(18, 30)) == datetime(2027, 1, 1, 0, 17, tzinfo=timezone.utc)


def test_workday_is_never_scheduled():
    text = (ROOT / ".github/workflows/workday.yml").read_text()
    assert "workflow_dispatch" in text and "cron" not in text


def test_publishing_says_what_happened():
    assert "not installed" in local.publish_page(which=lambda name: None)
    calls = []
    done = lambda code: lambda args, **kw: calls.append(args) or SimpleNamespace(returncode=code, stderr="not signed in\n")  # noqa: E731
    assert "being rebuilt" in local.publish_page(lambda name: name, done(0)) and calls[0][-1] == "publish.yml"
    assert (ROOT / ".github/workflows/publish.yml").exists()
    assert "gh says: not signed in" in local.publish_page(lambda name: name, done(1))
