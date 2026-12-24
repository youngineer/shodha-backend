import json
from datetime import timedelta

from radar import boards, startups, trends
from radar.dedupe import merge
from radar.http import FetchError
from radar.pay import make
from radar.sources import a16z, ashby, greenhouse, lever
from radar.util import iso, load_config, now_utc

NOW = now_utc()
ago = lambda days: iso(NOW - timedelta(days=days))  # noqa: E731


def job(n, days, **kw):
    return {"id": f"x:{n}", "track": "Software", "level": "Mid", "region": "APAC", "first_seen": ago(days), "posted_at": None, "desc_complete": True, "skills": ["Python"], "work_mode": "Remote",
            "company_type": "Enterprise", "visa": "Yes", "relocation": "No", "salary_usd_annual_est": None, **kw}


def test_windows_count_jobs_by_the_day_they_opened():
    jobs = [job(1, 0.5), job(2, 5), job(3, 20, salary_usd_annual_est=100_000), job(4, 0.1, posted_at=ago(60)[:10]), job(5, 300, closed_at=ago(3))]
    got = trends.compute(jobs, NOW, ago(400))["windows"]
    assert [got[w]["added"] for w in trends.WINDOWS] == [1, 2, 2, 3, 4, 5]
    assert got["monthly"]["salary"]["all"] == {"n": 1, "median_usd": 100_000, "average_usd": 100_000}
    assert got["weekly"]["closed"] == 1 and got["daily"]["closed"] == 0 and got["daily"]["open_now"] == 4


def test_changes_only_when_both_periods_were_collected():
    jobs = [job(1, 1), job(2, 9, skills=[])]
    young, old = trends.compute(jobs, NOW, ago(10)), trends.compute(jobs, NOW, ago(30))
    assert young["collected_days"] == 10 and "added_before" not in young["windows"]["weekly"]
    assert old["windows"]["weekly"]["added_before"] == 1 and old["windows"]["weekly"]["skills"][0]["change"] == 100


def test_an_empty_database_gives_empty_windows():
    got = trends.compute([], NOW, iso(NOW))
    assert got["collected_days"] == 0 and all(w["added"] == 0 and w["salary"]["all"] == {"n": 0} for w in got["windows"].values())


def listing(source, **kw):
    return {"id": f"{source}:1", "source": source, "company": "Acme", "title": "FPGA Engineer", "url": "https://jobs.example/1", "locations": ["Tokyo"], "country": "Japan", "countries": ["Japan"],
            "city": "Tokyo", "first_seen": ago(1), "work_mode": "Unspecified", "investor_tags": [], **kw}


def test_a_copy_on_a_vc_board_adds_its_tags_and_pay():
    pay = make(100000, 120000, "USD", "yearly")
    got = merge([listing("a16z", id="a16z:9", company_type="Startup / VC-Backed", investor_tags=["a16z"], work_mode="Hybrid", work_mode_basis="source", **pay),
                 listing("ashby", investor_tags=["Sequoia"], company_type="Enterprise")])
    assert len(got) == 1 and got[0]["source"] == "ashby" and got[0]["sources"] == ["a16z", "ashby"]
    assert got[0]["investor_tags"] == ["Sequoia", "a16z"] and got[0]["salary_max"] == 120000 and got[0]["work_mode"] == "Hybrid" and got[0]["company_type"] == "Enterprise"


def test_the_employers_own_pay_wins():
    got = merge([listing("a16z", id="a16z:9", **make(1000, 2000, "USD", "monthly")), listing("ashby", **make(90000, 95000, "USD", "yearly"))])
    assert got[0]["salary_max"] == 95000


def test_greenhouse_jobs_on_one_page_stay_apart():
    one = listing("greenhouse", url="https://acme.example/careers/job?gh_jid=1111111")
    two = listing("a16z", id="a16z:9", url="https://acme.example/careers/job?gh_jid=2222222", title="Firmware Engineer")
    assert len(merge([one, two])) == 2


def page(items, total):
    text = json.dumps({"jobs": items}).replace("{", "{", 1)[:-1] + f',"total":{total},"countKind":"exact"}}'
    return f'<script>self.__next_f.push([1,{json.dumps(text)}])</script>'


ITEM = {"id": "ats:1", "ats_posting_id": "9", "title": "Embedded Engineer", "apply_url": "https://jobs.ashbyhq.com/acme/1", "company_name": "Acme", "company_slug": "acme",
        "normalized_locations": [{"label": "Seoul, South Korea"}], "remote": False, "hybrid": True, "workplace_type": None, "salary_min": 90000, "salary_max": 120000, "salary_currency": "USD",
        "salary_period": "year", "posted_at": "2026-12-20T00:00:00Z", "company_stage": "Series B", "active": True}


def test_a16z_board_reads_pages_skips_known_companies_and_survives_a_bad_page():
    class Fake:
        asked = []

        def get_text(self, url):
            self.asked.append(url)
            if url.endswith("sitemap.xml"):
                return "".join(f"<loc>https://jobs.a16z.com/jobs/{s}</loc>" for s in ("known", "acme", "broken"))
            if url.endswith("broken"):
                raise FetchError("changed", 500)
            return page([ITEM], 1)
    http = Fake()
    raws, read, turn, note = a16z.fetch({"url": "https://jobs.a16z.com"}, http, {"companies_per_run": 5}, lambda s: s == "known", 0)
    assert not any(u.endswith("/known") for u in http.asked) and read == {"acme"} and "1 pages failed" in note
    assert raws[0]["company_type"] == "Startup / VC-Backed"
    assert raws[0]["work_mode"] == "hybrid" and raws[0]["salary"]["salary_max"] == 120000 and raws[0]["locations"] == ["Seoul, South Korea"]


def test_a16z_doubled_dollar_signs_and_listed_companies():
    items, _ = a16z.parse_page(page([{**ITEM, "compensation_summary": "$$90K - $120K", "company_stage": "IPO"}], 1))
    raw = a16z.raw_job(items[0])
    assert raw["salary"]["salary_raw"] == "$90K - $120K" and raw["company_type"] == "Enterprise"


def test_feed_links_are_read_from_the_page_and_must_fit_the_company():
    html = '<a href="https://jobs.ashbyhq.com/Acme%20Robotics/x">Jobs</a> <script src="https://boards.greenhouse.io/embed/job_board/js?for=acmerobotics"></script> <a href="https://jobs.lever.co/othercorp">x</a>'
    assert startups.feeds_in(html) == [("ashby", "Acme Robotics"), ("greenhouse", "acmerobotics"), ("lever", "othercorp")]
    assert startups.belongs("Acme Robotics", "Acme", "https://acme.io") and not startups.belongs("othercorp", "Acme", "https://acme.io")


def test_find_feed_follows_the_careers_link():
    class Fake:
        def get_text(self, url):
            return {"https://acme.io": '<a href="/about">About</a><a href="/careers">Careers</a><a href="https://jobs.lever.co/partner">p</a>',
                    "https://acme.io/careers": '<a href="https://jobs.lever.co/acme">Open roles</a>'}[url]
    assert startups.find_feed("Acme", "https://acme.io", Fake()) == {"source": "lever", "slug": "acme"}


def test_batch_codes():
    assert [boards.batch_code(b) for b in ("Winter 2025", "Spring 2025", "Unspecified", None)] == ["W25", "X25", None, None]


def test_every_board_is_either_readable_or_says_why_not():
    for board in load_config("vc_boards.json")["boards"]:
        assert board["blocked"] or board["kind"] in ("yc", "a16z")


class One:
    def __init__(self, data):
        self.data = data

    def get(self, url):
        return self.data


def test_feeds_give_pay_and_work_mode():
    a = ashby.fetch({"slug": "x"}, One({"jobs": [{"id": "1", "title": "T", "workplaceType": "Remote", "compensation": {"scrapeableCompensationSalarySummary": "$207K - $285K", "summaryComponents": [
        {"compensationType": "EquityCashValue"}, {"compensationType": "Salary", "interval": "1 YEAR", "currencyCode": "USD", "minValue": 207000, "maxValue": 285000}]}}]}))[0][0]
    assert a["work_mode"] == "Remote" and a["salary"]["salary_raw"] == "$207K - $285K" and a["salary"]["salary_usd_annual_est"] == 246000
    g = greenhouse.fetch({"slug": "x"}, One({"jobs": [{"id": 1, "title": "T", "metadata": [{"name": "Location Type", "value": "On-Site"}],
                                                       "pay_input_ranges": [{"min_cents": 100, "max_cents": 200, "currency_type": "USD", "title": "Annual Salary:"}, {"min_cents": 22280000, "max_cents": 29000000, "currency_type": "USD", "title": "Annual Salary:"}]}]}))[0][0]
    assert g["work_mode"] == "On-site" and g["salary"]["salary_min"] == 222800
    v = lever.fetch({"slug": "x"}, One([{"id": "1", "text": "T", "workplaceType": "hybrid", "salaryRange": {"min": 50, "max": 60, "currency": "USD", "interval": "per-hour-wage"}}]))[0][0]
    assert v["work_mode"] == "hybrid" and v["salary"]["salary_period"] == "hourly"
