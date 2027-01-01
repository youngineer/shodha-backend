from datetime import datetime, timezone

from ..http import FetchError
from ..pay import make, period_of
from ..util import html_to_text

HOSTS = {"global": "api.lever.co", "eu": "api.eu.lever.co"}


def fetch(company, http, config=None):
    host = HOSTS[company.get("instance", "global")]
    data = http.get(f"https://{host}/v0/postings/{company['slug']}?mode=json")
    if not isinstance(data, list):
        raise FetchError(f"{company['name']}: Lever's feed has an unexpected shape")
    jobs = []
    for item in data:
        categories = item.get("categories") or {}
        locations = categories.get("allLocations") or [categories.get("location") or ""]
        parts = [item.get("descriptionPlain") or html_to_text(item.get("description"))]
        for section in item.get("lists") or []:
            parts.append(f"{section.get('text') or ''}:\n{html_to_text(section.get('content'))}")
        parts.append(item.get("additionalPlain") or html_to_text(item.get("additional")))
        created = item.get("createdAt")
        pay = item.get("salaryRange") or {}
        jobs.append({
            "ext_id": item["id"],
            "title": (item.get("text") or "").strip(),
            "url": item.get("hostedUrl"),
            "locations": [loc for loc in locations if loc],
            "country_codes": [item["country"]] if item.get("country") else [],
            "posted_at": datetime.fromtimestamp(created / 1000, timezone.utc).strftime("%Y-%m-%d") if created else None,
            "description": "\n".join(p for p in parts if p),
            "work_mode": item.get("workplaceType"),
            "salary": make(pay.get("min"), pay.get("max"), pay.get("currency"), period_of(pay.get("interval"))),
        })
    return jobs, True
