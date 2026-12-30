"""Workable career sites, read from the public jobs feed: https://help.workable.com/hc/en-us/articles/115012771647

The documented address www.workable.com/api/accounts/<slug> redirects to the one used here. One request returns every open job with its text.
apply.workable.com/robots.txt disallows nothing (30 December 2026).
"""
from urllib.parse import quote

from ..http import FetchError
from ..util import html_to_text
from .listing import Listing

EMPTY = "the feed lists no jobs, check that the employer still uses this board"


def company_key(company):
    return company["slug"].lower()


def home(company):
    return f"https://apply.workable.com/{quote(company['slug'])}/"


def _places(item):
    """[(text, country code)]. A job in several cities is one row per city, all with the same shortcode."""
    found = [(", ".join(p for p in (loc.get("city"), loc.get("country")) if p), loc.get("countryCode"))
             for loc in item.get("locations") or [] if not loc.get("hidden")]
    return [p for p in found if p[0]] or [(", ".join(p for p in (item.get("city"), item.get("country")) if p), None)]


def fetch(company, http, config=None):
    data = http.get(f"https://apply.workable.com/api/v1/widget/accounts/{quote(company['slug'])}?details=true")
    jobs = {}
    try:
        for item in data["jobs"]:
            job = jobs.setdefault(item["shortcode"], {
                "ext_id": item["shortcode"],
                "title": item["title"].strip(),
                "url": f"https://apply.workable.com/{company['slug']}/j/{item['shortcode']}/",
                "locations": [],
                "country_codes": [],
                "posted_at": (item.get("published_on") or "")[:10] or None,
                "work_mode": "remote" if item.get("telecommuting") else None,
                "description": html_to_text(item.get("description")),
                "req_id": item.get("code") or None,
            })
            for text, code in _places(item):
                if text and text not in job["locations"]:
                    job["locations"].append(text)
                if code and code not in job["country_codes"]:
                    job["country_codes"].append(code)
    except (KeyError, TypeError, AttributeError):
        raise FetchError(f"{company['name']}: Workable's feed has an unexpected shape") from None
    return Listing(list(jobs.values()), bool(jobs), note="" if jobs else EMPTY)
