"""Eightfold counts one caller's requests across all its employers, so the radar has to stay slow, stop early and pick up later."""
import copy
import re
import threading
import time
from datetime import timedelta

import pytest

from radar import pipeline
from radar.classify import is_business_title
from radar.http import Challenged, FetchError, Http, LaneStopped, challenge, describe_refusal
from radar.sources import company_id
from radar.storage import JsonStorage
from radar.tenants import Tenants
from radar.util import iso, load_config, now_utc

NOW = now_utc()
COMPANIES = [{"name": n, "group": "chips", "source": "eightfold", "host": f"jobs.{n}.example", "domain": f"{n}.example"} for n in ("aa", "bb", "cc", "dd")]
WAF = {"x-amzn-waf-action": "captcha", "server": "CloudFront"}


class Reply:
    def __init__(self, status=200, body=None, headers=None, text="<html>"):
        self.status_code, self._body, self.text, self.headers = status, body, text, {"Content-Type": "text/html; charset=utf-8", **(headers or {})}

    def json(self):
        return self._body


class Site:
    """Every Eightfold employer at once. `refuse(host, kind, count)` returns a Reply to send instead of the real one."""

    def __init__(self, jobs=30, refuse=lambda host, kind, count: None):
        self.jobs, self.refuse, self.asked, self.sent, self.busy, self.worst = jobs, refuse, [], [], 0, 0
        self.lock = threading.Lock()

    def row(self, n):
        return {"id": 1000 + n, "name": "FPGA Engineer", "locations": ["Singapore"], "standardizedLocations": ["SG"], "postedTs": (NOW - timedelta(days=self.jobs - n)).timestamp()}

    def request(self, method, url, headers=None, **kw):
        host = url.split("/")[2]
        kind = "text" if "position_details" in url else "list" if "/search" in url else "robots" if url.endswith("robots.txt") else "home"
        with self.lock:
            self.busy += 1
            self.worst = max(self.worst, self.busy)
            self.asked.append((host, kind))
            self.sent.append((url, headers or {}))
            count = self.asked.count((host, kind))
        time.sleep(0.001)
        with self.lock:
            self.busy -= 1
        if kind != "robots" and (answer := self.refuse(host, kind, count)):
            return answer
        if kind == "list":
            start = int(re.search(r"start=(\d+)", url)[1])
            newest = range(self.jobs - 1 - start, max(-1, self.jobs - 11 - start), -1)
            return Reply(body={"data": {"positions": [self.row(n) for n in newest], "count": self.jobs}})
        if kind == "text":
            n = int(re.search(r"position_id=(\d+)", url)[1]) - 1000
            return Reply(body={"data": {**self.row(n), "jobDescription": "<p>VHDL, 0-2 years of experience.</p>" * 12}})
        return Reply(text="User-agent: *\nDisallow: /\nAllow: /careers\nAllow: /api/pcsx\n" if kind == "robots" else "<html>")

    def count(self, kind, host=None):
        return sum(k == kind and host in (None, h) for h, k in self.asked)


@pytest.fixture
def visit(tmp_path, monkeypatch):
    settings = copy.deepcopy(load_config("settings.json"))
    settings["http"].update(delay_seconds={"eightfold": 0, "default": 0}, rest_between_employers={}, parallel_hosts=6)
    storage = JsonStorage(tmp_path / "data", tmp_path / "cache")

    def run(site, companies=COMPANIES[:1], now=NOW):
        """One run. Everything it knows comes from storage, as after a restart."""
        monkeypatch.setattr(Http, "_session", lambda self, host=None: site)
        health = storage.load_doc("health").get("sources", {})
        pipeline.fetch_companies(storage, companies, settings, now, health, tenants=Tenants(storage, settings["workday"], clock=lambda: now))
        storage.save_doc("health", {"sources": health})
        return health
    run.storage, run.settings = storage, settings
    return run


def saved(visit, company=COMPANIES[0]):
    return visit.storage.load_company(company_id(company)).get("jobs", {})


def test_aws_waf_is_recognized_by_its_header_or_its_page():
    assert challenge(Reply(405, headers=WAF)) == "AWS WAF bot challenge (captcha)"
    assert challenge(Reply(202, headers={"x-amzn-waf-action": "challenge"})) == "AWS WAF bot challenge (challenge)"
    assert "captcha" in challenge(Reply(405, text="<script>window.awsWafCookieDomainList = [];</script>"))
    assert challenge(Reply(429, headers={"cf-mitigated": "challenge"})) == "bot challenge"
    assert challenge(Reply(405, headers={"Allow": "POST"}, text="Method Not Allowed")) == ""
    assert describe_refusal(Reply(405, headers=WAF))["headers"]["x-amzn-waf-action"] == "captcha"


def test_a_challenge_during_the_texts_stops_them_at_once_and_keeps_the_jobs(visit):
    site = Site(refuse=lambda host, kind, count: Reply(405, headers=WAF) if kind == "text" and count > 4 else None)
    health = visit(site)[company_id(COMPANIES[0])]
    assert site.count("text") == 5
    assert health["status"] == "ok" and health["open_jobs"] == 30 and "26 descriptions still to fetch" in health["note"]
    host = visit.storage.load_doc("workday")["hosts"][COMPANIES[0]["host"]]
    assert host["next_try"] == iso(NOW + timedelta(hours=4)) and host["evidence"]["headers"]["x-amzn-waf-action"] == "captcha"


@pytest.mark.parametrize("status", [403, 405])
def test_plain_refusals_stop_the_texts_after_three_in_a_row(visit, status):
    site = Site(refuse=lambda host, kind, count: Reply(status, text="no") if kind == "text" and count > 2 else None)
    assert visit(site)[company_id(COMPANIES[0])]["open_jobs"] == 30
    assert site.count("text") == 5


def test_a_single_refusal_or_a_missing_job_does_not_stop_the_texts(visit):
    site = Site(refuse=lambda host, kind, count: Reply(403 if count % 3 else 404) if kind == "text" and count % 4 else None)
    visit(site)
    assert site.count("text") == visit.settings["eightfold"]["max_new_descriptions_per_company"]


def test_a_run_reads_a_limited_number_of_texts_newest_first_and_never_twice(visit):
    site = Site(jobs=60)
    visit(site)
    assert site.count("text") == 25 == visit.settings["eightfold"]["max_new_descriptions_per_company"]
    asked = [int(re.search(r"position_id=(\d+)", url)[1]) for url, _ in site.sent if "position_details" in url]
    assert asked == list(range(1059, 1034, -1))
    for hours, texts, pages in ((6, 25, 1), (12, 10, 1), (18, 0, 1)):  # later checks read one page of the list, not all six
        site = Site(jobs=60)
        visit(site, now=NOW + timedelta(hours=hours))
        assert (site.count("text"), site.count("list")) == (texts, pages)
    assert all(j["desc_complete"] for j in saved(visit).values()) and len(saved(visit)) == 60


def test_all_eightfold_employers_share_one_queue(visit):
    site = Site(jobs=12)
    visit(site, COMPANIES)
    assert site.worst == 1
    hosts = [h for h, _ in site.asked]
    assert len({h for h in hosts}) == 4 and sum(a != b for a, b in zip(hosts, hosts[1:])) == 3


def test_requests_and_employers_are_spaced_out():
    clock, calls = {"t": 0.0}, []
    http = Http({**load_config("settings.json")["http"], "jitter": 0}, sleep=lambda s: clock.__setitem__("t", clock["t"] + s), clock=lambda: clock["t"],
                platforms={c["host"]: "eightfold" for c in COMPANIES})
    http._session = lambda host=None: type("S", (), {"request": lambda self, method, url, **kw: calls.append(clock["t"]) or Reply(body={})})()
    http.get("https://jobs.aa.example/x")
    http.get("https://jobs.aa.example/y")
    http.rest("https://jobs.aa.example/")
    http.get("https://jobs.bb.example/x")
    assert calls == [0, 2.5, 32.5]


def test_two_refusing_employers_pause_the_platform_and_close_nothing(visit):
    visit(Site(jobs=12), COMPANIES)
    before = {c["name"]: len(saved(visit, c)) for c in COMPANIES}
    site = Site(jobs=12, refuse=lambda host, kind, count: Reply(405, headers=WAF))
    later = NOW + timedelta(days=3)
    health = visit(site, COMPANIES, later)
    assert len({h for h, _ in site.asked}) == 2 and {x["status"] for x in health.values()} == {"deferred"}
    assert all(x["open_jobs"] == 12 and x["last_success"] == iso(NOW) for x in health.values())
    assert "AWS WAF bot challenge (captcha)" in health[company_id(COMPANIES[0])]["note"]
    assert {c["name"]: sum(not j["closed_at"] and not j["missing_days"] for j in saved(visit, c).values()) for c in COMPANIES} == before


def test_a_list_cut_off_by_a_challenge_continues_where_it_stopped(visit):
    site = Site(jobs=100, refuse=lambda host, kind, count: Reply(405, headers=WAF) if kind == "list" and count > 6 else None)
    health = visit(site)[company_id(COMPANIES[0])]
    assert health["status"] == "partial" and health["last_success"] is None and "60 of 100 postings read so far" in health["note"] and site.count("text") == 0
    site = Site(jobs=100)
    health = visit(site, now=NOW + timedelta(hours=6))[company_id(COMPANIES[0])]
    assert health["status"] == "ok" and health["open_jobs"] == 100 and site.count("list") == 5


def test_the_careers_page_comes_first_and_is_named_as_the_referer(visit):
    site = Site(jobs=1)
    visit(site)
    assert [k for _, k in site.asked] == ["robots", "home", "list", "text"]
    assert site.sent[2][1]["Referer"] == "https://jobs.aa.example/careers" and site.sent[3][1]["Referer"].endswith("/careers/job/1000")


def test_a_real_method_error_is_not_called_a_challenge(visit):
    http = Http(visit.settings["http"], platforms={"jobs.aa.example": "eightfold"})
    http._session = lambda host=None: Site(refuse=lambda *_: Reply(405, headers={"Allow": "POST"}, text="Method Not Allowed"))
    with pytest.raises(FetchError) as err:
        http.get("https://jobs.aa.example/api/pcsx/search")
    assert not isinstance(err.value, LaneStopped) and err.value.status == 405
    http._session = lambda host=None: Site(refuse=lambda *_: Reply(405, headers=WAF))
    with pytest.raises(Challenged):
        http.get("https://jobs.aa.example/api/pcsx/search")


def test_full_readings_are_spread_over_several_runs(visit):
    visit(Site(jobs=60), COMPANIES)
    later, full = NOW + timedelta(hours=49), []
    for run in range(3):
        site = Site(jobs=60)
        visit(site, COMPANIES, later + timedelta(hours=6 * run))
        full.append({h for h, k in site.asked if site.count("list", h) == 6})
        assert all(site.count("list", c["host"]) == 1 for c in COMPANIES if c["host"] not in full[-1])
    assert [len(x) for x in full] == [2, 2, 0] and not full[0] & full[1]


def test_a_stopped_run_keeps_every_finished_company_and_the_pages_read(visit, monkeypatch):
    def stop(host, kind, count):
        if host == "jobs.bb.example" and kind == "list" and count == 25:
            raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        visit(Site(jobs=300, refuse=stop), COMPANIES[:2])
    assert len(saved(visit)) == 300 and len(visit.storage.load_descriptions(company_id(COMPANIES[0]))) == 25
    site = Site(jobs=300)
    visit(site, COMPANIES[:2], NOW + timedelta(hours=6))
    assert site.count("list", "jobs.bb.example") == 11 and len(saved(visit, COMPANIES[1])) == 300  # 20 of 30 pages were saved, one is read again


def test_sitemap_employers_have_a_limit_of_their_own(visit):
    assert (visit.settings["eightfold"]["max_new_descriptions_per_company"], visit.settings["eightfold"]["max_new_descriptions_per_sitemap"]) == (25, 80)
    company, urls = {**COMPANIES[0], "feed": "sitemap"}, "".join(f"<url><loc>https://jobs.aa.example/careers/job/{n}-fpga-engineer-singapore</loc></url>" for n in range(1, 101))
    page = '<script type="application/ld+json">{"@type": "JobPosting", "title": "FPGA Engineer", "description": "VHDL."}</script>'

    def answer(host, kind, count):
        return Reply(text=f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>' if count == 2 else page) if count > 1 else None
    site = Site(refuse=answer)
    assert "20 descriptions still to fetch" in visit(site, [company])[company_id(company)]["note"] and len(saved(visit, company)) == 80


@pytest.mark.parametrize("title, business", [
    ("Internship - Finance", True), ("Senior Specialist SCM", True), ("Compensation Specialist", True), ("Internship - Corporate Communications", True),
    ("Global Trade Compliance Intern (Summer 2027)", True), ("Senior Data Scientist – Finance", False), ("Communications Systems Engineer", False),
    ("Wireless Communications Intern", False), ("SAP FICO Solution Architect", False), ("Senior Verification Engineer", False), ("Staff Specialist", False)])
def test_only_clear_business_titles_are_left_out_of_the_text_queue(title, business):
    assert is_business_title(title) is business
