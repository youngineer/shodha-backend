"""Grab's own job feed: https://www.grab.careers/en/jobs/xml/?rss=true, linked from its careers page. One file with every job and its text.

robots.txt, 30 December 2026: everything is allowed.
"""
import re
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

from ..http import FetchError
from ..util import html_to_text
from .listing import Listing

FEED = "https://www.grab.careers/en/jobs/xml/?rss=true"


def company_key(company):
    return "grab"


def home(company):
    return "https://www.grab.careers/"


def _date(text):
    try:
        return parsedate_to_datetime(text).strftime("%Y-%m-%d")
    except (TypeError, ValueError):
        return None


def parse_feed(text):
    if "<!DOCTYPE" in text[:2000] or "<!ENTITY" in text[:2000]:
        raise FetchError("the Grab feed is not a plain job feed")
    try:
        root = ET.fromstring(text.strip().encode())
    except ET.ParseError:
        raise FetchError("the Grab feed could not be read") from None
    if root.tag != "source" or root.find("publisher") is None:
        raise FetchError("the Grab feed has a new shape")
    jobs = {}
    for item in root.iter("job"):
        get = lambda name: re.sub(r"\s+", " ", item.findtext(name) or "").strip()
        ext_id = get("apijobid")
        if not ext_id or not get("title"):
            raise FetchError("the Grab feed has a job without a number or title")
        place = ", ".join(dict.fromkeys(p for p in (get("city"), get("state"), get("country")) if p))
        # Several postings can share one requisition number, one for each place.
        jobs[ext_id] = {"ext_id": ext_id, "title": get("title"), "url": get("url"), "locations": [place] if place else [], "country_codes": [],
                        "posted_at": _date(get("date")), "description": html_to_text(item.findtext("description")), "work_mode": get("remotetype") or None,
                        "req_id": get("referencenumber") or None}
    return list(jobs.values())


def fetch(company, http, config=None):
    jobs = parse_feed(http.get_text(FEED))
    # The feed states no total, so an empty one is not taken as proof that every job is gone.
    return Listing(jobs, bool(jobs))
