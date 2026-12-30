"""JazzHR career sites (<slug>.applytojob.com), read from JazzHR's XML job feed at app.jazz.co/feeds/export/jobs/<slug>.

One request returns every open job with its text. app.jazz.co/robots.txt disallows only /cb (30 December 2026).
The feed has no posting date. It answers 404 for an unknown employer and 410 for one that left.
"""
import re
import xml.etree.ElementTree as ET
from urllib.parse import quote

from ..http import FetchError
from ..util import html_to_text
from .listing import Listing

EMPTY = "the feed lists no jobs, check that the employer still uses this board"


def company_key(company):
    return company["slug"].lower()


def home(company):
    return "https://app.jazz.co/"


def fetch(company, http, config=None):
    problem = FetchError(f"{company['name']}: JazzHR's feed has an unexpected shape")
    text = http.get_text(f"{home(company)}feeds/export/jobs/{quote(company['slug'])}")
    if "<!DOCTYPE" in text[:2000] or "<!ENTITY" in text[:2000]:
        raise problem
    try:
        root = ET.fromstring(re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text).strip())
    except ET.ParseError:
        raise problem from None
    if root.tag != "jobs" or root.find("publisher") is None:
        raise problem
    jobs = {}
    for item in root.findall("job"):
        ext_id, title, url, status = ((item.findtext(k) or "").strip() for k in ("id", "title", "url", "status"))
        if not ext_id or not title or not url:
            raise problem
        if status and status.lower() != "open":
            continue
        place = ", ".join(p for k in ("city", "state", "country") if (p := (item.findtext(k) or "").strip()))
        jobs[ext_id] = {
            "ext_id": ext_id,
            "title": title,
            "url": url,
            "locations": [place] if place else [],
            "country_codes": [],
            "posted_at": None,
            "description": html_to_text(item.findtext("description")),
            "req_id": (item.findtext("internalcode") or "").strip() or None,
        }
    return Listing(list(jobs.values()), bool(jobs), note="" if jobs else EMPTY)
