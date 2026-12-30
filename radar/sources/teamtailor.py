"""Teamtailor career sites, read from their documented RSS feed: https://support.teamtailor.com/en/articles/11171756-rss-feed-how-to-guide

/jobs.rss takes per_page and offset and holds the full text of every job. It states no total, so pages are read until one comes back empty.
The career hosts disallow /app/, /messages/, /messenger/, /facebook/tab/ and /jobs/internal/ in robots.txt (30 December 2026), not the feed.
"""
import re
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

from ..http import FetchError
from ..util import html_to_text
from .listing import Listing

PAGE = 100
_TT = "{https://teamtailor.com/locations}"
_MODES = {"onsite": "on-site", "hybrid": "hybrid", "fully": "remote"}
EMPTY = "the feed lists no jobs, check that the employer still uses this board"


def _host(company):
    """`host` is for employers with their own domain."""
    return (company.get("host") or f"{company['slug']}.teamtailor.com").lower()


def company_key(company):
    return company["slug"].lower() if company.get("slug") else _host(company)


def home(company):
    return f"https://{_host(company)}/"


def _date(text):
    try:
        return parsedate_to_datetime(text).strftime("%Y-%m-%d")
    except (TypeError, ValueError):
        return None


def _place(node):
    city, country = (node.findtext(f"{_TT}{k}") or "" for k in ("city", "country"))
    return ", ".join(p.strip() for p in (city, country) if p.strip()) or (node.findtext(f"{_TT}name") or "").strip()


def _parse(text, name):
    problem = FetchError(f"{name}: Teamtailor's feed has an unexpected shape")
    if "<!DOCTYPE" in text[:2000] or "<!ENTITY" in text[:2000]:
        raise problem
    try:
        root = ET.fromstring(re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text).strip())
    except ET.ParseError:
        raise problem from None
    if root.tag != "rss" or root.find("channel") is None:
        raise problem
    jobs = []
    for item in root.iter("item"):
        url, title = (item.findtext("link") or "").strip(), (item.findtext("title") or "").strip()
        match = re.search(r"/jobs/(\d+)", url)
        if not match or not title:
            raise problem
        jobs.append({
            "ext_id": match[1],
            "title": title,
            "url": url,
            "locations": list(dict.fromkeys(p for node in item.iter(f"{_TT}location") if (p := _place(node)))),
            "country_codes": [],
            "posted_at": _date(item.findtext("pubDate")),
            "work_mode": _MODES.get(item.findtext("remoteStatus")),
            "description": html_to_text(item.findtext("description")),
        })
    return jobs


def fetch(company, http, config=None):
    jobs, offset = {}, 0
    for _ in range((config or {}).get("max_pages", 20)):
        page = _parse(http.get_text(f"{home(company)}jobs.rss?per_page={PAGE}&offset={offset}"), company["name"])
        if not page:
            return Listing(list(jobs.values()), bool(jobs), note="" if jobs else EMPTY)
        fresh = {j["ext_id"]: j for j in page if j["ext_id"] not in jobs}
        if not fresh:
            return Listing(list(jobs.values()), False, note="the feed repeated a page")
        jobs.update(fresh)
        offset += len(page)
    return Listing(list(jobs.values()), False, note="page limit reached")
