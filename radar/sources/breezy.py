"""Breezy HR career sites, read from the public JSON feed at <slug>.breezy.hr/json.

The feed lists every published job without its text. The text comes from the JobPosting data that each job's own page carries for search engines.
The career hosts disallow nothing for us in robots.txt (30 December 2026). Unknown employers and closed jobs answer 404.
"""
import json
import re

from ..http import FetchError
from ..pay import parse
from ..util import html_to_text
from .listing import Listing

EMPTY = "the feed lists no jobs, check that the employer still uses this board"
_DATA = re.compile(r"<script[^>]*application/ld\+json[^>]*>(.*?)</script>", re.S | re.I)


def company_key(company):
    return company["slug"].lower()


def home(company):
    return f"https://{company['slug'].lower()}.breezy.hr/"


def _mode(places):
    """remote_details.value is "remote", "remote-location" or "hybrid..."."""
    for place in places:
        if place.get("is_remote"):
            return "hybrid" if "hybrid" in ((place.get("remote_details") or {}).get("value") or "") else "remote"
    return None


def _job(item):
    places = item.get("locations") or [item.get("location") or {}]
    names = [", ".join(p for p in (loc.get("city"), (loc.get("state") or {}).get("name"), (loc.get("country") or {}).get("name")) if p) or loc.get("name")
             for loc in places]
    codes = list(dict.fromkeys(c for loc in places if (c := (loc.get("country") or {}).get("id"))))
    return {
        "ext_id": item["id"],
        "title": item["name"].strip(),
        "url": item["url"],
        "path": item["friendly_id"],
        "locations": list(dict.fromkeys(n for n in names if n)),
        "country_codes": codes,
        "posted_at": (item.get("published_date") or "")[:10] or None,
        "description": None,
        "work_mode": _mode(places),
        "salary": parse(f"Pay: {item['salary']}", (places[0].get("country") or {}).get("name")) if item.get("salary") else None,
    }


def fetch(company, http, config=None):
    data = http.get(f"{home(company)}json")
    try:
        if not isinstance(data, list):
            raise TypeError
        jobs = {j["ext_id"]: j for j in map(_job, data)}
    except (KeyError, TypeError, AttributeError):
        raise FetchError(f"{company['name']}: Breezy's feed has an unexpected shape") from None
    return Listing(list(jobs.values()), bool(jobs), note="" if jobs else EMPTY)


def describe(company, http, path):
    for block in _DATA.findall(http.get_text(f"{home(company)}p/{path}")):
        try:
            data = json.loads(block, strict=False)
        except ValueError:
            continue
        if isinstance(data, dict) and data.get("@type") == "JobPosting":
            return {
                "title": (data.get("title") or "").strip(),
                "locations": [],  # the feed already names every location, this page only the first
                "posted_at": None,  # datePosted is the day the job was drafted, the feed has the publishing date
                "description": html_to_text(data.get("description")),
                "work_mode": None,
                "open": True,
            }
    raise FetchError(f"{company['name']}: Breezy's job page {path} has no job data")
