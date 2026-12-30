"""Adapters of larger employers and platforms, with answers trimmed from the real ones of 30 December 2026."""
import json
import re

import pytest

from radar.http import FetchError
from radar.sources import (avature, bytedance, careersgov, eightfold, google, grab, jobvite, oracle, phenom, shopee, sitemap, taleo, tokyodev)


class FakeHttp:
    """answer(url, body) returns the reply. A FetchError is raised."""

    def __init__(self, answer):
        self.answer, self.asked = answer, []

    def _ask(self, url, json=None, **_):
        self.asked.append((url, json))
        reply = self.answer(url, json) if callable(self.answer) else self.answer
        if isinstance(reply, Exception):
            raise reply
        return reply

    get = post = get_text = _ask


def offset_of(url, name):
    return int(re.search(rf"[?&,;]{name}=(\d+)", url)[1])


# Every paged source: (module, company, page(first row, total)) where page builds the answer for a request.

LAM = {"name": "Lam Research", "source": "eightfold", "host": "careers.lamresearch.com", "domain": "lamresearch.com"}
TI = {"name": "Texas Instruments", "source": "oracle", "host": "edbz.fa.us2.oraclecloud.com", "site": "CX", "careers": "careers.ti.com/en/sites/CX"}
CISCO = {"name": "Cisco", "source": "phenom", "host": "careers.cisco.com", "slug": "cisco"}
SHOPEE = {"name": "Shopee", "source": "shopee", "slug": "shopee"}
BYTEDANCE = {"name": "ByteDance", "source": "bytedance", "slug": "bytedance"}
POWER = {"name": "Power Integrations", "source": "jobvite", "slug": "power-integrations"}
TEXTRON = {"name": "Textron", "source": "taleo", "tenant": "textron", "section": "textron", "portal": "8140753014"}
MACQUARIE = {"name": "Macquarie", "source": "avature", "host": "recruitment.macquarie.com", "path": "en_US/careers"}


def eightfold_row(n):
    return {"id": 1099556153504 + n, "displayJobId": str(204180 + n), "name": "Field Service Engineer 1", "locations": ["SG-Singapore (3301)"],
            "standardizedLocations": ["SG"], "postedTs": 1798632332, "workLocationOption": "onsite", "positionUrl": f"/careers/job/{1099556153504 + n}"}


def eightfold_page(total):
    def answer(url, _):
        if url.endswith("/careers"):
            return "<html>"
        start = offset_of(url, "start")
        return {"status": 200, "data": {"positions": [eightfold_row(n) for n in range(start, min(start + 10, total))], "count": answer.says}}
    answer.says = total
    return answer


def oracle_row(n):
    return {"Id": str(25018462 + n), "Title": "Senior Test Engineer", "PostedDate": "2026-12-30", "PrimaryLocation": "Wilayah Persekutuan Kuala Lumpur, Malaysia",
            "PrimaryLocationCountry": "MY", "WorkplaceTypeCode": None, "secondaryLocations": [{"Name": "Singapore", "CountryCode": "SG"}]}


def oracle_page(total):
    def answer(url, _):
        start = offset_of(url, "offset")
        return {"items": [{"TotalJobsCount": answer.says, "requisitionList": [oracle_row(n) for n in range(start, min(start + 100, total))]}]}
    answer.says = total
    return answer


def phenom_row(n):
    return {"jobSeqNo": f"CISCISGLOBAL{2030828 + n}EXTERNALENGLOBAL", "reqId": str(2030828 + n), "title": "Solutions Engineer (Security)", "RemoteType": "Hybrid",
            "multi_location": ["Singapore, Central Singapore, Singapore", "Hanoi, Hà Nội, Vietnam"], "postedDate": "2026-12-14T00:00:00.000+0000"}


def phenom_page(total):
    def answer(url, body):
        rows = [phenom_row(n) for n in range(body["from"], min(body["from"] + body["size"], total))]
        return {"refineSearch": {"status": 200, "hits": len(rows), "totalHits": answer.says, "data": {"jobs": rows}}}
    answer.says = total
    return answer


def shopee_page(total):
    def answer(url, _):
        if "city" in url:
            return {"code": 0, "data": [{"region_id": 24, "region_name": "Singapore", "cities": [{"city_id": 25, "city_name": "Singapore"}]}]}
        start = offset_of(url, "offset")
        return {"code": 0, "data": {"total_count": answer.says, "job_list": [
            {"job_id": f"J{2204097 + n:08}", "job_name": "Backend Engineer", "city_id": 25, "job_description": "<ul><li>Build services</li></ul>", "requirements": "<p>Go</p>",
             "sub_team_description": ""} for n in range(start, min(start + 100, total))]}}
    answer.says = total
    return answer


def bytedance_page(total):
    def answer(_, body):
        return {"code": 0, "data": {"count": answer.says, "job_post_list": [
            {"id": str(7622928619368401157 + n), "code": f"A{71281 + n}", "title": "Edge Network Engineer", "description": "Run the edge.", "requirement": "BGP.",
             "city_info": {"en_name": "Singapore", "parent": {"en_name": "Singapore", "parent": None}}} for n in range(body["offset"], min(body["offset"] + 100, total))]}}
    answer.says = total
    return answer


def jobvite_page(total):
    def answer(url, _):
        start = offset_of(url, "p") * 50
        rows = "".join(f'<tr><td class="jv-job-list-name">\n <a href="/power-integrations/job/oX{n}">Device Modeling &amp; Test Engineer</a>\n </td>\n'
                       f'<td class="jv-job-list-location">\n\n San Jose,\n California\n </td></tr>' for n in range(start, min(start + 50, total)))
        return f'<table>{rows}</table><div class="jv-pagination-text">{start + 1}-{min(start + 50, total)} of {answer.says}</div>'
    answer.says = total
    return answer


def taleo_page(total):
    def answer(_, body):
        start = (body["pageNo"] - 1) * 25
        return {"careerSectionUnAvailable": False, "pagingData": {"currentPageNo": body["pageNo"], "pageSize": 25, "totalCount": answer.says}, "requisitionList": [
            {"jobId": str(n), "contestNo": str(344171 + n), "column": ["FPGA Engineer", '["US-Maryland-Hunt Valley"]', "12/28/2026"], "linkedColumn": 0, "locationsColumns": [1]}
            for n in range(start, min(start + 25, total))]}
    answer.says = total
    return answer


def avature_page(total):
    def answer(url, _):
        start = offset_of(url, "jobOffset") if "jobOffset" in url else 0
        rows = "".join(f'<h3 class="title"><a class="link" href="https://recruitment.macquarie.com/en_US/careers/JobDetail?jobId={25741 + n}"> Equities Data Analytics Intern </a></h3>'
                       f'<img class="icon" alt="Office Location:" loading="lazy" /> <p> Hong Kong Office </p>' for n in range(start, min(start + 9, total)))
        return (f'{rows}<div>{start + 1}-{min(start + 9, total)} of {answer.says} results</div>'
                '<a href="https://recruitment.macquarie.com/en_US/careers/SearchJobs/?jobRecordsPerPage=9&jobOffset=9">2</a>')
    answer.says = total
    return answer


PAGED = [(eightfold, LAM, eightfold_page, 23), (oracle, TI, oracle_page, 230), (phenom, CISCO, phenom_page, 230), (shopee, SHOPEE, shopee_page, 230),
         (bytedance, BYTEDANCE, bytedance_page, 230), (jobvite, POWER, jobvite_page, 120), (taleo, TEXTRON, taleo_page, 60), (avature, MACQUARIE, avature_page, 23)]
NAMES = [module.__name__.rsplit(".", 1)[-1] for module, *_ in PAGED]


@pytest.mark.parametrize("module, company, page, total", PAGED, ids=NAMES)
def test_every_page_is_read_until_the_reported_total(module, company, page, total):
    listing = module.fetch(company, FakeHttp(page(total)))
    jobs, complete = listing
    assert len({j["ext_id"] for j in jobs}) == len(jobs) == listing.reported == total and complete


@pytest.mark.parametrize("module, company, page, total", PAGED, ids=NAMES)
def test_a_short_list_is_not_complete(module, company, page, total):
    answer = page(total)
    answer.says = total + 40
    listing = module.fetch(company, FakeHttp(answer))
    assert len(listing[0]) == total and not listing[1] and listing.reported == total + 40


@pytest.mark.parametrize("module, company, page, total", PAGED, ids=NAMES)
def test_the_page_limit_is_admitted(module, company, page, total):
    assert not module.fetch(company, FakeHttp(page(total)), {"max_pages": 1})[1]


@pytest.mark.parametrize("module, company", [(m, c) for m, c, *_ in PAGED], ids=NAMES)
@pytest.mark.parametrize("reply", [{}, [], {"data": None}, "<html>Just a moment...</html>"], ids=["empty", "list", "no data", "page"])
def test_an_unknown_answer_is_an_error_not_an_empty_board(module, company, reply):
    text = module in (jobvite, avature)
    with pytest.raises(FetchError):
        module.fetch(company, FakeHttp(str(reply) if text else reply))


def test_a_total_without_jobs_is_an_error():
    with pytest.raises(FetchError, match="lists none"):
        eightfold.fetch(LAM, FakeHttp({"data": {"positions": [], "count": 1379}}))


def test_a_failure_halfway_keeps_what_was_read():
    pages = eightfold_page(40)
    listing = eightfold.fetch(LAM, FakeHttp(lambda url, body: FetchError("HTTP 429", 429) if "start=20" in url else pages(url, body)))
    assert len(listing[0]) == 20 and not listing[1] and "429" in listing.note


def first(module, company, page):
    return module.fetch(company, FakeHttp(page(1)))[0][0]


def test_rows_are_read():
    job = first(eightfold, LAM, eightfold_page)
    assert (job["ext_id"], job["req_id"], job["country_codes"], job["posted_at"], job["work_mode"]) == ("1099556153504", "204180", ["SG"], "2026-12-30", None)
    assert job["url"] == "https://careers.lamresearch.com/careers/job/1099556153504"
    job = first(oracle, TI, oracle_page)
    assert job["url"] == "https://careers.ti.com/en/sites/CX/job/25018462" and job["country_codes"] == ["MY", "SG"] and job["locations"][1] == "Singapore"
    job = first(phenom, CISCO, phenom_page)
    assert job["url"] == "https://careers.cisco.com/global/en/job/CISCISGLOBAL2030828EXTERNALENGLOBAL/Solutions-Engineer-Security"
    assert (job["req_id"], job["posted_at"], job["work_mode"], len(job["locations"])) == ("2030828", "2026-12-14", "Hybrid", 2)
    job = first(shopee, SHOPEE, shopee_page)
    assert (job["locations"], job["description"]) == (["Singapore"], "Build services\nGo") or "Build services" in job["description"]
    job = first(bytedance, BYTEDANCE, bytedance_page)
    assert (job["locations"], job["country_codes"], job["req_id"], job["description"]) == (["Singapore"], ["SG"], "A71281", "Run the edge.\nBGP.")
    job = first(jobvite, POWER, jobvite_page)
    assert (job["title"], job["locations"]) == ("Device Modeling & Test Engineer", ["San Jose, California"])
    job = first(taleo, TEXTRON, taleo_page)
    assert (job["ext_id"], job["posted_at"], job["locations"]) == ("344171", "2026-12-28", ["US-Maryland-Hunt Valley"])
    job = first(avature, MACQUARIE, avature_page)
    assert (job["ext_id"], job["title"], job["locations"]) == ("25741", "Equities Data Analytics Intern", ["Hong Kong"])


POSTING = {"@context": "http://schema.org", "@type": "JobPosting", "datePosted": "2026-12-17", "title": "Senior CPU Verification Software Engineer",
           "description": "<p><strong>About the role</strong><br>Computer architecture.</p>",
           "jobLocation": [{"@type": "Place", "address": {"@type": "PostalAddress", "addressLocality": "Austin", "addressRegion": "Texas", "addressCountry": "United States"}}]}
JOB_PAGE = f'<html><script type="application/ld+json">{json.dumps(POSTING)}</script></html>'


def urls(*addresses):
    return '<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' + "".join(f"<url><loc>{a}</loc></url>" for a in addresses) + "</urlset>"


def test_sitemap_sites():
    arm, renesas = {"name": "Arm", "host": "careers.arm.com"}, {"name": "Renesas", "host": "jobs.renesas.com", "sitemap": "vacanciessitemap.xml"}
    http = FakeHttp(urls("https://careers.arm.com/category/verification-jobs/33099/8337216/1",
                         "https://careers.arm.com/job/austin/senior-cpu-verification-software-engineer/33099/104721995136", "https://other.example/job/a/b/1/2"))
    (job,), complete = sitemap.fetch(arm, http)
    assert complete and (job["ext_id"], job["title"], job["fallback_locations"]) == ("104721995136", "senior cpu verification software engineer", ["austin"])
    http = FakeHttp(urls("https://jobs.renesas.com/job/principal-engineer-in-noida-india-jid-2909"))
    (job,), _ = sitemap.fetch(renesas, http)
    assert http.asked[0][0] == "https://jobs.renesas.com/vacanciessitemap.xml" and (job["ext_id"], job["title"], job["fallback_locations"]) == ("2909", "principal engineer", ["noida india"])
    text = sitemap.describe(arm, FakeHttp(JOB_PAGE), "/job/austin/x/33099/104721995136")
    assert (text["title"], text["locations"], text["posted_at"], text["open"]) == (POSTING["title"], ["Austin, Texas, United States"], "2026-12-17", True)
    for bad in (urls(), "<!DOCTYPE html><html></html>", "not xml"):
        with pytest.raises(FetchError):
            sitemap.fetch(arm, FakeHttp(bad))


def test_eightfold_sitemap_and_texts():
    site = {"name": "Qualcomm", "host": "careers.qualcomm.com", "domain": "qualcomm.com", "feed": "sitemap"}
    (job,), complete = eightfold.fetch(site, FakeHttp(urls("https://careers.qualcomm.com/careers", "https://careers.qualcomm.com/careers/job/446722999779-reliability-engineer-staff-hsinchu-city-taiwan")))
    assert complete and job["title"] == "reliability engineer staff hsinchu city taiwan" and job["title_from_url"]
    assert eightfold.describe(site, FakeHttp(JOB_PAGE), job["path"])["display_title"] == POSTING["title"]
    with pytest.raises(FetchError):
        eightfold.describe(site, FakeHttp("<html>gone</html>"), job["path"])
    text = eightfold.describe(LAM, FakeHttp({"data": {**eightfold_row(0), "jobDescription": "<p>Service tools.</p>"}}), "1099556153504")
    assert text["description"] == "Service tools." and text["open"] and text["country_codes"] == ["SG"]


def test_oracle_and_phenom_texts():
    detail = {**oracle_row(0), "ExternalDescriptionStr": "<div>Change the world.</div>", "ExternalQualificationsStr": "<ul><li>C</li></ul>"}
    text = oracle.describe(TI, FakeHttp({"items": [detail]}), "25018462")
    assert "Change the world." in text["description"] and "C" in text["description"] and text["open"]
    with pytest.raises(FetchError) as gone:
        oracle.describe(TI, FakeHttp({"items": []}), "1")
    assert gone.value.status == 404
    assert "Computer architecture." in phenom.describe(CISCO, FakeHttp(JOB_PAGE), "/global/en/job/X/Y")["description"]


def test_avature_capped_site_is_searched_by_term():
    def answer(url, _):
        term = url.split("SearchJobs/")[1]
        if not term:
            return avature_page(999)(url, None).replace("of 999", "of 999+")
        return avature_page(3)(url, None)
    listing = avature.fetch(MACQUARIE, FakeHttp(answer), {"searches": ["FPGA", "RTL"]})
    assert len(listing[0]) == 3 and not listing[1] and listing.reported is None and "search terms" in listing.note


def field(kind, text):
    return f'<div class="article__content__view__field__{kind}">{text}</div>'


def test_avature_job_page():
    page = ('<meta property="og:title" content="Application Engineer, Test &amp;amp; Measurement">'
            + field("label", "City / Region") + field("value", "Tokyo") + field("label", "Date posted") + field("value", "06-Aug-2026")
            + field("label", "Lead Recruiter") + field("value", "Someone " * 40) + field("value", "Support customers. " * 20))
    job = avature.describe(MACQUARIE, FakeHttp(page), "en_US/careers/JobDetail/17164")
    assert (job["title"], job["locations"], job["posted_at"]) == ("Application Engineer, Test & Measurement", ["Tokyo"], "2026-08-06")
    assert "Support customers." in job["description"] and "Someone" not in job["description"]


def test_jobvite_and_taleo_job_pages():
    page = ('<h2 class="jv-header">Device Modeling Engineer</h2><p class="jv-job-detail-meta">Engineering<span class="jv-inline-separator"></span>San Jose, California'
            '<span class="jv-inline-separator"></span>Req.Num.: 1234</p><div class="jv-job-detail-description"><p>Model devices.</p></div></article>')
    job = jobvite.describe(POWER, FakeHttp(page), "/power-integrations/job/oX1")
    assert (job["locations"], job["req_id"], job["description"]) == (["San Jose, California"], "1234", "Model devices.")
    values = ["1542348", "true", "1542348", "false", "Submission", "false", "1542348", "false", "true", "FPGA Engineer", "344171", "344171", "", "!*!%3Cp%3EDesign logic.%3C/p%3E", "US-Arizona", "12/28/2026"]
    job = taleo.describe(TEXTRON, FakeHttp("fillList('requisitionDescriptionInterface', 'descRequisition', [" + ",".join(f"'{v}'" for v in values) + "]);"), "/x")
    assert (job["title"], job["description"], job["posted_at"]) == ("FPGA Engineer", "Design logic.", "2026-12-28")
    for module, company in ((jobvite, POWER), (taleo, TEXTRON)):
        with pytest.raises(FetchError):
            module.describe(company, FakeHttp("<html></html>"), "/x")


def test_grab_feed():
    item = ("<job><title>Senior Software Engineer</title><date>Wed, 30 Dec 2026 08:00:00 GMT</date><referencenumber>REF6564V</referencenumber><apijobid>744000169368669</apijobid>"
            "<url>https://www.grab.careers/en/jobs/744000169368669/</url><city>Jakarta</city><country>Indonesia</country><description><![CDATA[<p>Go.</p>]]></description></job>")
    feed = "<source><publisher>Grab</publisher>{}</source>"
    (job,), complete = grab.fetch({}, FakeHttp(feed.format(item)))
    assert complete and (job["ext_id"], job["req_id"], job["locations"], job["posted_at"], job["description"]) == ("744000169368669", "REF6564V", ["Jakarta, Indonesia"], "2026-12-30", "Go.")
    assert not grab.fetch({}, FakeHttp(feed.format("")))[1]
    for bad in ("<html/>", "nonsense", feed.format("<job/>")):
        with pytest.raises(FetchError):
            grab.fetch({}, FakeHttp(bad))


def test_careers_gov_front_page():
    data = '{"jobs":[' + json.dumps({"id": "15", "jobSource": "hrp", "name": "Software Engineer", "agency": "GovTech", "experienceLevels": ["1 - 3 years", "4 - 6 years"],
                                      "activityTimestamp": 1798588800000}, separators=(",", ":")) + "]}"
    (job,), complete = careersgov.fetch({}, FakeHttp(f"<script>self.__next_f.push([1,{json.dumps(data)}])</script>"))
    assert complete and job["title"] == "Software Engineer | GovTech" and job["country_codes"] == ["SG"] and "1+ years" in job["description"]
    with pytest.raises(FetchError):
        careersgov.fetch({}, FakeHttp("<html></html>"))


@pytest.mark.parametrize("module, up, gone", [
    (google, "<title>AI Engineer — Google Careers</title>", "<title>Jobs search — Google Careers</title><p>Job not found.</p>"),
    (tokyodev, '<script>{"@type":"JobPosting"}</script>', FetchError("HTTP 404", 404))])
def test_only_a_clear_answer_says_that_a_job_is_gone(module, up, gone):
    assert module.describe({}, FakeHttp(up), "1-x")["open"]
    with pytest.raises(FetchError) as answer:
        module.describe({}, FakeHttp(gone), "1-x")
    assert answer.value.status == 404
    with pytest.raises(FetchError) as odd:
        module.describe({}, FakeHttp("<title>Sorry</title>"), "1-x")
    assert odd.value.status is None
