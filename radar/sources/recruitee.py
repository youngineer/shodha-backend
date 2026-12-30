"""Recruitee career sites, read from the documented Careers Site API: https://docs.recruitee.com/reference/offers

GET /api/offers/ on the employer's own career host returns every published job with its text. The career hosts disallow only /v/ in robots.txt
(30 December 2026). api.recruitee.com disallows everything and is not used.
"""
from ..http import FetchError
from ..pay import NONE, make, period_of
from ..util import html_to_text
from .listing import Listing

EMPTY = "the feed lists no jobs, check that the employer still uses this board"


def _host(company):
    """`host` is for employers with their own domain, such as careers.qblox.com."""
    return (company.get("host") or f"{company['slug']}.recruitee.com").lower()


def company_key(company):
    return company["slug"].lower() if company.get("slug") else _host(company)


def home(company):
    return f"https://{_host(company)}/"


def _pay(salary):
    salary = salary or {}
    try:
        return make(salary.get("min"), salary.get("max"), salary.get("currency"), period_of(salary.get("period")))
    except ValueError:
        return dict(NONE)


def _job(item):
    english = (item.get("translations") or {}).get("en") or {}
    places = item.get("locations") or [item]
    return {
        "ext_id": str(item["id"]),
        "title": (english.get("title") or item["title"]).strip(),
        "url": item["careers_url"],
        "locations": list(dict.fromkeys(t for p in places if (t := ", ".join(s.strip() for s in (p.get("city"), p.get("country")) if s) or p.get("name")))),
        "country_codes": list(dict.fromkeys(p["country_code"].upper() for p in places if p.get("country_code"))),
        "posted_at": (item.get("published_at") or "")[:10] or None,
        "work_mode": next((mode for mode in ("hybrid", "remote", "on_site") if item.get(mode)), None),
        "salary": _pay(item.get("salary")),
        "description": "\n".join(t for key in ("description", "requirements") if (t := html_to_text(english.get(key) or item.get(key)))),
    }


def fetch(company, http, config=None):
    data = http.get(f"{home(company)}api/offers/")
    try:
        jobs = {j["ext_id"]: j for j in map(_job, data["offers"])}
    except (KeyError, TypeError, AttributeError):
        raise FetchError(f"{company['name']}: Recruitee's feed has an unexpected shape") from None
    return Listing(list(jobs.values()), bool(jobs), note="" if jobs else EMPTY)
