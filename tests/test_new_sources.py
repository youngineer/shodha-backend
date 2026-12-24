import copy
import time

import pytest

from radar import pipeline
from radar.geo import locate
from radar.http import FetchError
from radar.sources import company_id, smartrecruiters, successfactors
from radar.storage import JsonStorage
from radar.store import CompanyStore
from radar.util import load_config, now_utc

HOST = {"name": "ST", "source": "successfactors", "host": "careers.example"}
URLSET = """<?xml version="1.0" encoding="UTF-8"?><?xml-stylesheet type="text/xsl" href="https://careers.example/view/xsl/sitemapssl.xsl"?>
<urlset xmlns="http://www.google.com/schemas/sitemap/0.9">
<url><loc>https://careers.example/job/Singapore-Senior-FPGA-Engineer-%28R&amp;D%29/11/</loc><lastmod>2026-12-19</lastmod></url>
<url><loc>https://careers.example/siaec/job/Accountant/12/</loc></url>
<url><loc>https://careers.example/job/Fremont-Firmware-Engineer-CA-94536/13/</loc></url>
<url><loc>https://careers.example/go/All-jobs/99/</loc></url></urlset>"""
RSS = """<?xml version="1.0" encoding="UTF-8" ?><rss version="2.0" xmlns:g="http://base.google.com/ns/1.0"><channel><title>Jobs</title>
<item><title>RF Engineer (Contract) (Hanoi, VN, 11312)</title><description><![CDATA[&lt;p&gt;Design RF parts.&lt;/p&gt;]]></description>
<link>https://careers.example/job/Hanoi-RF-Engineer-11312/21/</link><g:location>Hanoi, VN, 11312</g:location></item></channel></rss>"""
PAGE = """<html><head><meta property="og:title" content="FPGA Engineer" /></head><body><span class="joblayouttoken-label">Job Title: </span>
<span class="rtltextaligneligible" lang="en-US">FPGA Engineer (R&amp;D)</span><span class="joblayouttoken-label">Posting Start Date:&nbsp;</span>
<span class="rtltextaligneligible" lang="en-US">12/7/26</span><span class="joblayouttoken-label">Job Location: </span><span class="rtltextaligneligible">Bangalore, IND </span>
<span class="joblayouttoken-label">Job Description: </span><span class="rtltextaligneligible"><p>Write <span>VHDL</span> &lt;fast&gt;.</p><ul><li>2+ years of experience</li></ul>%s</span></body></html>""" % ("<p>About the team.</p>" * 12)


class FakeHttp:
    def __init__(self, pages):
        self.pages, self.asked = pages, []

    def get_text(self, url):
        self.asked.append(url)
        return self.pages[url]

    get = get_text

    def stopped(self, url):
        return False


def test_sitemap_with_addresses_only():
    jobs = successfactors.parse_sitemap(URLSET)
    assert [j["ext_id"] for j in jobs] == ["11", "12", "13"]
    assert jobs[0]["title"] == "Singapore Senior FPGA Engineer (R&D)" and jobs[0]["description"] is None
    assert locate(jobs[2]["fallback_locations"])["country"] == "United States"
    assert [j["ext_id"] for j in successfactors.parse_sitemap(URLSET, "siaec")] == ["12"]


def test_rss_style_sitemap_needs_no_job_pages():
    job, = successfactors.parse_sitemap(RSS)
    assert (job["title"], job["country_codes"], job["description"]) == ("RF Engineer (Contract)", ["VN"], "Design RF parts.")


@pytest.mark.parametrize("text", ["<html>", "<sitemapindex/>", '<!DOCTYPE x [<!ENTITY a "b">]><urlset/>'])
def test_other_files_are_errors_and_not_empty_boards(text):
    with pytest.raises(FetchError):
        successfactors.parse_sitemap(text)


def test_job_page_fields():
    job = successfactors.parse_job(PAGE)
    assert (job["display_title"], job["locations"], job["posted_at"]) == ("FPGA Engineer", ["Bangalore, IND"], "2026-12-07")
    assert job["description"].startswith("Write VHDL <fast>.\n2+ years of experience")


def test_only_relevant_pages_are_opened_and_only_once(tmp_path):
    storage, settings = JsonStorage(tmp_path / "data", tmp_path / "cache"), copy.deepcopy(load_config("settings.json"))
    base = "https://careers.example"
    http = FakeHttp({f"{base}/sitemap.xml": URLSET, f"{base}/job/Singapore-Senior-FPGA-Engineer-%28R&D%29/11/": PAGE, f"{base}/job/Fremont-Firmware-Engineer-CA-94536/13/": PAGE})
    for _ in range(2):
        pipeline.update_company(storage, HOST, http, settings, now_utc(), time.monotonic() + 60)
    assert sorted(u.rsplit("/", 2)[1] for u in http.asked if "/job/" in u) == ["11", "13"]
    job = CompanyStore(storage, company_id(HOST)).jobs["11"]
    assert (job["title"], job["country"], job["min_years"], job["track"]) == ("FPGA Engineer", "India", 2, "FPGA/RTL")


def test_smartrecruiters_pages_through_the_board():
    def posting(n):
        return {"id": str(n), "name": "FPGA Engineer", "releasedDate": "2026-12-01T10:00:00.000Z", "location": {"city": "Sydney", "region": "NSW", "country": "au"}}
    base = "https://api.smartrecruiters.com/v1/companies/Acme/postings"
    http = FakeHttp({f"{base}?limit=100&offset=0": {"totalFound": 101, "content": [posting(n) for n in range(100)]},
                     f"{base}?limit=100&offset=100": {"totalFound": 101, "content": [posting(100)]},
                     f"{base}/7": {"active": True, "postingUrl": "https://jobs.smartrecruiters.com/Acme/7-fpga", "jobAd": {"sections": {"jobDescription": {"title": "Job", "text": "<p>Use Vivado</p>"}}}}})
    company = {"name": "Acme", "source": "smartrecruiters", "slug": "Acme"}
    jobs, complete = smartrecruiters.fetch(company, http, {"max_pages": 20})
    assert len(jobs) == 101 and complete and jobs[0]["country_codes"] == ["AU"]
    assert not smartrecruiters.fetch(company, http, {"max_pages": 1})[1]
    assert smartrecruiters.describe(company, http, "7")["description"] == "Job\nUse Vivado"
