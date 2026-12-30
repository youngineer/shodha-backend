"""Phenom career sites: the list from the /widgets call their search page makes (not documented), the text from the public job page.

On 30 December 2026 robots.txt on the hosts checked blocked paths such as /apply, /chatbot and /px-widgets, but neither
/widgets nor the job pages.
company: host, path (the site's country and language, "global/en" by default) and slug.
"""
import re
from urllib.parse import quote

from ..http import FetchError
from .eightfold import paged, posting

PAGE = 100
MAX_PAGES = 100


def company_key(company):
    return company["slug"].lower()


def home(company):
    return f"https://{company['host']}/{company.get('path', 'global/en')}"


def _row(item, company):
    ext_id, title = str(item["jobSeqNo"]), item["title"].strip()
    path = f"/{company.get('path', 'global/en')}/job/{quote(ext_id)}/{quote(re.sub(r'[^A-Za-z0-9]+', '-', title).strip('-') or 'job')}"
    places = item.get("multi_location") or [item.get("location") or item.get("cityStateCountry")]
    return {
        "ext_id": ext_id,
        "req_id": str(item.get("reqId") or item.get("jobId") or "") or None,
        "title": title,
        "url": f"https://{company['host']}{path}",
        "path": path,
        "locations": list(dict.fromkeys(p for p in places if p)),
        "country_codes": [],
        "posted_at": (item.get("postedDate") or "")[:10] or None,
        "description": None,
        "work_mode": re.sub(r"\s*only$", "", item.get("RemoteType") or "", flags=re.I) or None,
    }


def fetch(company, http, config=None):
    country, language = company.get("path", "global/en").split("/")
    body = {"lang": f"{language}_{country}", "country": country, "deviceType": "desktop", "pageName": "search-results", "siteType": "external",
            "ddoKey": "refineSearch", "sortBy": "Most recent", "keywords": "", "jobs": True, "counts": True, "global": True, "size": PAGE,
            "all_fields": [], "selected_fields": {}, "locationData": {}}

    def read(offset):
        data = http.post(f"https://{company['host']}/widgets", json={**body, "from": offset})
        try:
            result = data["refineSearch"]
            rows = result["data"]["jobs"]
            return [_row(item, company) for item in rows], len(rows), int(result["totalHits"])
        except (AttributeError, KeyError, TypeError, ValueError):
            raise FetchError(f"{company['host']}: the job list has an unexpected format") from None

    return paged(read, (config or {}).get("max_pages", MAX_PAGES))


def describe(company, http, path):
    return posting(http.get_text(f"https://{company['host']}{path}"))
