"""One employer's refusal must not silence the others, and nothing learned may be lost when a run ends."""
import copy
from datetime import timedelta

import pytest

from radar import lease, pipeline
from radar.http import Challenged, Http, LaneStopped, describe_refusal
from radar.sources import company_id
from radar.storage import JsonStorage
from radar.tenants import Tenants
from radar.util import iso, load_config, now_utc

NOW = now_utc()
NAMES = ("aa", "bb", "cc", "dd", "ee", "ff")
COMPANIES = [{"name": n.upper(), "source": "workday", "tenant": n, "server": "wd1", "site": "Ext"} for n in NAMES]


class Reply:
    def __init__(self, status=200, body=None, headers=None, text=""):
        self.status_code, self._body, self.text = status, body, text
        self.headers = {"Content-Type": "text/html; charset=utf-8", **(headers or {})}

    def json(self):
        return self._body


class Site:
    """Every Workday employer, some of them behind a challenge."""

    def __init__(self, blocked=(), retry_after=None):
        self.blocked, self.retry_after, self.asked = set(blocked), retry_after, []

    def request(self, method, url, **kw):
        tenant = url.split("//")[1].split(".")[0]
        self.asked.append(tenant)
        if tenant in self.blocked:
            return Reply(429, headers={"cf-mitigated": "challenge", **({"Retry-After": self.retry_after} if self.retry_after else {})}, text="<p>Just a moment</p>")
        if url.endswith("robots.txt"):
            return Reply(text="User-agent: *\nAllow: /")
        if method == "POST":
            return Reply(body={"total": 1, "jobPostings": [{"title": "FPGA Engineer", "externalPath": "/job/Singapore/FPGA-Engineer_R1", "locationsText": "Singapore", "postedOn": "Posted Today"}]})
        return Reply(body={"jobPostingInfo": {"title": "FPGA Engineer", "location": "Singapore", "startDate": "2026-12-01", "jobDescription": "<p>VHDL, 0-2 years of experience.</p>" * 12}})


@pytest.fixture
def world(tmp_path, monkeypatch):
    settings = copy.deepcopy(load_config("settings.json"))
    settings["http"]["delay_seconds"] = {"myworkdayjobs.com": 0, "default": 0}
    storage = JsonStorage(tmp_path / "data", tmp_path / "cache")

    def visit(site, now=NOW, companies=COMPANIES):
        """One run. Everything it knows comes from storage, as after a restart."""
        monkeypatch.setattr(Http, "_session", lambda self, host=None: site)
        tenants = Tenants(storage, settings["workday"], clock=lambda: now)
        health = storage.load_doc("health").get("sources", {})
        due, waiting = pipeline.workday_due(companies, settings, now, health, tenants)
        pipeline.fetch_companies(storage, due, settings, now, health, tenants=tenants, after=lambda: storage.save_doc("health", {"sources": health}))
        return [x["tenant"] for x in due], waiting, health
    visit.storage, visit.settings = storage, settings
    return visit


def status(health):
    return {k.split("-")[1]: v["status"] for k, v in health.items()}


def test_one_challenged_employer_does_not_stop_the_others(world):
    site = Site(blocked={"aa"})
    _, _, health = world(site)
    assert status(health) == {"aa": "deferred", **dict.fromkeys(NAMES[1:], "ok")}
    assert site.asked.count("aa") == 1  # no second attempt


def test_the_platform_pauses_only_after_different_employers_in_a_row(world):
    site = Site(blocked=NAMES)
    world(site)
    assert site.asked == list(NAMES[:4])
    site = Site(blocked={"aa", "bb", "cc", "ee"})  # dd answers in between
    world.storage.save_doc("workday", {})
    world(site)
    assert "ff" in site.asked


def test_cooldowns_survive_a_restart_and_grow(world):
    world(Site(blocked={"aa"}))
    due, waiting, _ = world(Site(), NOW + timedelta(hours=3))
    assert "aa" not in due and list(waiting) == [company_id(COMPANIES[0])]
    due, _, _ = world(Site(blocked={"aa"}), NOW + timedelta(hours=5))
    assert due == ["aa"]
    host = world.storage.load_doc("workday")["hosts"]["aa.wd1.myworkdayjobs.com"]
    assert host["challenges"] == 2 and host["next_try"] == iso(NOW + timedelta(hours=13))
    _, _, health = world(Site(), NOW + timedelta(hours=14))
    assert status(health)["aa"] == "ok" and world.storage.load_doc("workday")["hosts"]["aa.wd1.myworkdayjobs.com"]["challenges"] == 0


def test_retry_after_is_honoured_when_it_is_longer(world):
    world(Site(blocked={"aa"}, retry_after=str(3600 * 30)))
    assert world.storage.load_doc("workday")["hosts"]["aa.wd1.myworkdayjobs.com"]["next_try"] == iso(NOW + timedelta(hours=30))


def test_the_longest_unchecked_employer_goes_first(world):
    world(Site(), companies=COMPANIES[:3])
    world(Site(blocked=NAMES[3:5]), NOW + timedelta(hours=1), companies=COMPANIES[3:5])
    due, _, _ = world(Site(), NOW + timedelta(days=2))
    assert due == ["ff", "dd", "ee", "aa", "bb", "cc"]  # never tried, tried without success, then the oldest success


def test_robots_txt_is_kept_for_a_day(world):
    site = Site()
    world(site)
    first = len(site.asked)
    world(site, NOW + timedelta(hours=21))
    assert len(site.asked) - first < first


def test_the_evidence_holds_no_cookies_or_tokens():
    reply = Reply(429, headers={"cf-mitigated": "challenge", "Set-Cookie": "__cf_bm=secretcookie", "Retry-After": "60"},
                  text="<script>var t='abc'</script><h1>Just a moment</h1> 0123456789abcdef0123456789abcdef Client IP: 192.0.2.7 2001:db8::1:7")
    found = describe_refusal(reply)
    assert found["status"] == 429 and found["headers"]["cf-mitigated"] == "challenge" and found["body"] == "Just a moment [removed] Client IP: [address] [address]"
    assert "secretcookie" not in str(found) and "set-cookie" not in found["headers"]


def test_a_second_run_waits_and_then_gives_up(tmp_path):
    storage, waits = JsonStorage(tmp_path / "data", tmp_path / "cache"), []
    with lease.only_run(storage, 0, print):
        with pytest.raises(lease.Busy):
            with lease.only_run(storage, 2, lambda message: None, waits.append):
                pass
    assert waits == [60, 60]
    with lease.only_run(storage, 0, print):
        pass


def test_a_killed_run_does_not_block_for_long(tmp_path):
    storage = JsonStorage(tmp_path / "data", tmp_path / "cache")
    assert storage.take_lease("killed", iso(NOW), iso(NOW + timedelta(minutes=15)))
    assert not storage.take_lease("next", iso(NOW + timedelta(minutes=5)), iso(NOW + timedelta(minutes=20)))
    assert storage.take_lease("next", iso(NOW + timedelta(minutes=16)), iso(NOW + timedelta(minutes=31)))


def test_a_challenge_is_reported_with_its_host():
    config = {**load_config("settings.json")["http"], "delay_seconds": {"myworkdayjobs.com": 0, "default": 0}}
    seen = []
    http = Http(config, on_challenge=seen.append)
    http._session = lambda host=None: Site(blocked={"kla"})
    with pytest.raises(Challenged):
        http.get("https://kla.wd1.myworkdayjobs.com/x")
    with pytest.raises(LaneStopped):
        http.get("https://kla.wd1.myworkdayjobs.com/x")
    assert [e.host for e in seen] == ["kla.wd1.myworkdayjobs.com"]
