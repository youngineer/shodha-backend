"""TokyoDev, a board of developer jobs in Japan open to people who do not speak Japanese. Used to find new employers.

Reads only the Atom feed the site advertises on its jobs page (<link rel="alternate" title="TokyoDev Jobs">): the 20 newest postings.
robots.txt, 30 December 2026: "Allow: /" except /c/ and /frames/. No terms of use page was found.
The feed names the employer but links to TokyoDev's page, not to the employer's own posting.
"""
import re
import xml.etree.ElementTree as ET

from ..http import FetchError
from ..pay import NONE, make
from .listing import Listing

FEED = "https://www.tokyodev.com/jobs/atom.xml"
_NS = {"a": "http://www.w3.org/2005/Atom"}
_MODES = (("Partially remote", "Hybrid"), ("Fully remote", "Remote"), ("No remote", "On-site"))
_PAY = re.compile(r"¥([\d.]+)M(?:\s*~\s*¥([\d.]+)M)?\s*$")


def company_key(company):
    return company.get("slug") or "tokyodev"


def home(company):
    return "https://www.tokyodev.com/jobs"


def _pay(summary):
    if not (found := _PAY.search(summary)):
        return dict(NONE)
    low, high = (float(n) * 1_000_000 if n else None for n in found.groups())
    return make(low, high, "JPY", "yearly")


def fetch(company, http, config=None):
    try:
        root = ET.fromstring(http.get_text(FEED).encode("utf-8"))
    except ET.ParseError:
        raise FetchError("TokyoDev: the feed is not XML") from None
    jobs = {}
    for entry in root.findall("a:entry", _NS):
        def text(path):
            return (entry.findtext(path, "", _NS) or "").strip()
        number = re.search(r"Job/(\d+)$", text("a:id"))
        link = entry.find("a:link[@rel='alternate']", _NS)
        employer, title, summary = text("a:author/a:name"), text("a:title"), text("a:summary")
        if not (number and link is not None and link.get("href") and employer and title):
            raise FetchError("TokyoDev: unexpected feed entry")
        jobs[number[1]] = {
            "ext_id": number[1],
            "company": employer,
            "title": title.removesuffix(f" at {employer}"),
            "url": link.get("href"),
            "path": link.get("href"),
            "locations": ["Japan"],
            "country_codes": ["JP"],
            "posted_at": text("a:published")[:10] or None,
            "description": summary,
            "work_mode": next((mode for words, mode in _MODES if words in summary), None),
            "salary": _pay(summary),
        }
    if not jobs:
        raise FetchError("TokyoDev: the feed has no entries")
    return Listing(list(jobs.values()), False, None, note="the feed holds only the newest postings")


def describe(company, http, path):
    """Whether a job that has left the feed is still up. A removed page answers 404."""
    if '"JobPosting"' not in http.get_text(path):
        raise FetchError("TokyoDev: the job page has no job data")
    return {"open": True}
