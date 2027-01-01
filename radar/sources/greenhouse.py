import re

from ..http import FetchError
from ..pay import NONE, make, period_of
from ..util import html_to_text
from ..workmode import normalise
from .listing import Listing

_MODE_FIELD = re.compile(r"work ?place|location type|work (?:mode|model|type|arrangement|location type)|remote|hybrid", re.I)


def _work_mode(metadata):
    """Some employers fill in a custom field for it."""
    for field in metadata or []:
        value = field.get("value")
        if _MODE_FIELD.search(field.get("name") or "") and (mode := normalise(value[0] if isinstance(value, list) and value else value)):
            return mode
    return None


def _pay(ranges):
    """The first range. Employers with several list one for each place or level."""
    for item in ranges or []:
        low, high = (item.get(k) and item[k] / 100 for k in ("min_cents", "max_cents"))
        period = period_of(f"{item.get('title') or ''} {html_to_text(item.get('blurb'))[:200]}") or ("yearly" if (high or low or 0) >= 20_000 else "hourly" if (high or low or 0) < 500 else None)
        pay = make(low, high, item.get("currency_type"), period)
        if pay["salary_raw"]:
            return pay
    return dict(NONE)


def fetch(company, http, config=None):
    data = http.get(f"https://boards-api.greenhouse.io/v1/boards/{company['slug']}/jobs?content=true&pay_transparency=true")
    if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
        raise FetchError(f"{company['name']}: Greenhouse's feed has an unexpected shape")
    jobs = []
    for item in data["jobs"]:
        location = (item.get("location") or {}).get("name") or ""
        # Offices are only a fallback: some boards tag every office on every job.
        offices = [o.get("location") or o.get("name") or "" for o in item.get("offices") or []]
        jobs.append({
            "ext_id": str(item["id"]),
            "title": (item.get("title") or "").strip(),
            "url": item.get("absolute_url"),
            "locations": [location] if location.strip() else offices[:5],
            "fallback_locations": offices[:5],
            "country_codes": [],
            "posted_at": (item.get("first_published") or item.get("updated_at") or "")[:10] or None,
            "description": html_to_text(item.get("content")),
            "work_mode": _work_mode(item.get("metadata")),
            "salary": _pay(item.get("pay_input_ranges")),
        })
    return Listing(jobs, True, (data.get("meta") or {}).get("total"))
