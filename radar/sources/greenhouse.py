from ..util import html_to_text


def fetch(company, http, config=None):
    data = http.get(f"https://boards-api.greenhouse.io/v1/boards/{company['slug']}/jobs?content=true")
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
        })
    return jobs, True
