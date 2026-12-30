"""BambooHR career sites, read from the JSON files behind each employer's public careers page.

/careers/list states the total and lists every open job, /careers/<id>/detail has the text. BambooHR does not document them.
The career hosts disallow nothing in robots.txt (30 December 2026). An employer that left redirects to bamboohr.com, which is an error here.
Many employers leave the country out. Set `default_country` in the config for those.
"""
from ..http import FetchError
from ..util import html_to_text
from .listing import Listing

_MODES = {"0": "on-site", "1": "remote", "2": "hybrid"}


def company_key(company):
    return company["slug"].lower()


def home(company):
    return f"https://{company['slug'].lower()}.bamboohr.com/"


def _places(item):
    own, ats = item.get("location") or {}, item.get("atsLocation") or {}
    parts = (own.get("city") or ats.get("city"), own.get("state") or ats.get("state") or ats.get("province"), own.get("addressCountry") or ats.get("country"))
    text = ", ".join(p for p in parts if p)
    return [text] if text else []


def _mode(item):
    return "remote" if item.get("isRemote") else _MODES.get(str(item.get("locationType")))


def fetch(company, http, config=None):
    data = http.get(f"{home(company)}careers/list")
    try:
        total = int(data["meta"]["totalCount"])
        jobs = {str(item["id"]): {
            "ext_id": str(item["id"]),
            "title": item["jobOpeningName"].strip(),
            "url": f"{home(company)}careers/{item['id']}",
            "path": str(item["id"]),
            "locations": _places(item),
            "country_codes": [],
            "posted_at": None,
            "description": None,
            "work_mode": _mode(item),
        } for item in data["result"]}
    except (KeyError, TypeError, ValueError, AttributeError):
        raise FetchError(f"{company['name']}: BambooHR's list has an unexpected shape") from None
    return Listing(list(jobs.values()), len(jobs) >= total, reported=total)


def describe(company, http, path):
    data = http.get(f"{home(company)}careers/{path}/detail")
    try:
        item = data["result"]["jobOpening"]
        text = html_to_text(item["description"])
        if item.get("compensation"):
            text = f"Compensation: {item['compensation']}\n{text}"
        return {
            "title": item["jobOpeningName"].strip(),
            "locations": _places(item),
            "posted_at": (item.get("datePosted") or "")[:10] or None,
            "description": text,
            "work_mode": _mode(item),
            "open": item.get("jobOpeningStatus") == "Open",
        }
    except (KeyError, TypeError, AttributeError):
        raise FetchError(f"{company['name']}: BambooHR's job {path} has an unexpected shape") from None
