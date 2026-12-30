"""Shopee and its sister company Monee (Sea Group), through the public job list careers.shopee.sg calls. Not documented.

robots.txt, 30 December 2026: neither ats.workatsea.com nor careers.shopee.sg has one (both answer with their web page), so nothing is disallowed.
Garena, also part of Sea, forbids robots in its site terms and is not read.
"""
from ..http import FetchError
from ..util import html_to_text
from .listing import Listing

API = "https://ats.workatsea.com/ats/api/v1/user"
PAGE = 100


def company_key(company):
    return "shopee"


def home(company):
    return "https://ats.workatsea.com/"


def _data(answer):
    try:
        if answer["code"] != 0:
            raise FetchError(f"ats.workatsea.com: the job list answered with code {answer['code']}")
        return answer["data"]
    except (KeyError, TypeError):
        raise FetchError("ats.workatsea.com: unexpected answer from the job list") from None


def _cities(http):
    """Jobs carry a city number only."""
    try:
        return {city["city_id"]: ", ".join(dict.fromkeys((city["city_name"], region["region_name"])))
                for region in _data(http.get(f"{API}/city/job_count/")) for city in region["cities"] or []}
    except (KeyError, TypeError):
        raise FetchError("ats.workatsea.com: unexpected list of cities") from None


def _job(item, cities):
    place = cities.get(item["city_id"])
    return {
        "ext_id": str(item["job_id"]), "title": item["job_name"].strip(), "url": f"https://careers.shopee.sg/job-detail/{item['job_id']}/",
        "locations": [place] if place else [], "country_codes": [], "posted_at": None,
        "description": "\n".join(filter(None, (html_to_text(item.get(k)) for k in ("sub_team_description", "job_description", "requirements")))),
    }


def fetch(company, http, config=None):
    cities, jobs, total = _cities(http), {}, 0
    for page in range((config or {}).get("max_pages", 60)):
        data = _data(http.get(f"{API}/job/list/?limit={PAGE}&offset={page * PAGE}"))
        try:
            total, items = int(data["total_count"]), data["job_list"] or []
            new = {j["ext_id"]: j for j in (_job(i, cities) for i in items) if j["ext_id"] not in jobs}
        except (KeyError, TypeError, ValueError, AttributeError):
            raise FetchError("ats.workatsea.com: unexpected answer from the job list") from None
        jobs.update(new)
        if len(jobs) >= total or not items:
            break
    return Listing(list(jobs.values()), len(jobs) >= total, total)
