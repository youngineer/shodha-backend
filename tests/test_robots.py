import pytest

from radar.http import FetchError, Http, RobotsDenied
from radar.robots import Rules
from tests.test_store_dedupe import CONFIG

DBS = "User-agent: *\nDisallow: /DBS_Careers/\nDisallow: /refreshFacet/\n"
SMARTRECRUITERS = "User-agent: LinkedInBot\nAllow: /v1/companies/\nUser-agent: *\nDisallow: /\n"
SUCCESSFACTORS = "User-agent: *\nDisallow: /services/\nDisallow: /talentcommunity/\n"


def test_rules_seen_on_real_sites():
    assert not Rules(DBS).allows("https://dbs.wd3.myworkdayjobs.com/DBS_Careers/")
    assert not Rules(SMARTRECRUITERS).allows("https://api.smartrecruiters.com/v1/companies/x/postings")
    assert Rules(SUCCESSFACTORS).allows("https://careers.example/job/Singapore-Engineer/1/")
    assert not Rules(SUCCESSFACTORS).allows("https://careers.example/services/rss/job/")


def test_longest_rule_wins_and_wildcards_work():
    rules = Rules("User-agent: *\nDisallow: /a\nAllow: /a/b\nDisallow: /*?page=\nDisallow: /x$\nCrawl-delay: 2")
    assert rules.allows("https://h/a/b/c") and not rules.allows("https://h/a/c")
    assert not rules.allows("https://h/jobs?page=2") and rules.allows("https://h/jobs")
    assert not rules.allows("https://h/x") and rules.allows("https://h/xy")
    assert rules.crawl_delay == 2


def test_a_group_for_us_replaces_the_general_one():
    rules = Rules("User-agent: *\nDisallow: /\n\nUser-agent: job-radar\nDisallow: /private\n")
    assert rules.allows("https://h/jobs") and not rules.allows("https://h/private")


class Reply:
    def __init__(self, status, text=""):
        self.status_code, self.text, self.headers = status, text, {"Content-Type": "text/plain; charset=utf-8"}

    def json(self):
        return {"ok": True}


def client(robots):
    http, sent = Http(CONFIG, sleep=lambda s: None, clock=lambda: 0, obey_robots=True), []

    class Session:
        def request(self, method, url, **kw):
            sent.append(url)
            if url.endswith("/robots.txt"):  # Workday answers 406 when asked for JSON
                assert kw["headers"]["Accept"].startswith("text/plain")
            return robots if url.endswith("/robots.txt") else Reply(200)
    http._session = lambda: Session()
    return http, sent


def test_a_disallowed_address_is_never_requested():
    http, sent = client(Reply(200, SMARTRECRUITERS))
    for _ in range(2):
        with pytest.raises(RobotsDenied):
            http.get("https://api.smartrecruiters.com/v1/companies/x/postings")
    assert sent == ["https://api.smartrecruiters.com/robots.txt"]


def test_no_robots_file_means_allowed():
    http, _ = client(Reply(404))
    assert http.get("https://h.example/jobs") == {"ok": True}


@pytest.mark.parametrize("status", [406, 429, 503])
def test_an_unreadable_robots_file_means_not_now(status):
    http, sent = client(Reply(status))
    with pytest.raises(FetchError) as err:
        http.get("https://h.example/jobs")
    assert not isinstance(err.value, RobotsDenied)
    assert all(url.endswith("/robots.txt") for url in sent)
