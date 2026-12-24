from ..util import html_to_text


def _place(address, fallback):
    postal = (address or {}).get("postalAddress") or {}
    text = ", ".join(p for p in (postal.get("addressLocality"), postal.get("addressRegion"), postal.get("addressCountry")) if p)
    # Keep both: some boards put only an office nickname in one of the fields.
    return "; ".join(dict.fromkeys(p for p in (text, fallback) if p))


def fetch(company, http, config=None):
    data = http.get(f"https://api.ashbyhq.com/posting-api/job-board/{company['slug']}")
    jobs = []
    for item in data["jobs"]:
        if item.get("isListed") is False:
            continue
        locations = [_place(item.get("address"), item.get("location"))]
        locations += [_place(s.get("address"), s.get("location")) for s in item.get("secondaryLocations") or []]
        jobs.append({
            "ext_id": item["id"],
            "title": (item.get("title") or "").strip(),
            "url": item.get("jobUrl"),
            "locations": [loc for loc in locations if loc],
            "country_codes": [],
            "posted_at": (item.get("publishedAt") or "")[:10] or None,
            "description": item.get("descriptionPlain") or html_to_text(item.get("descriptionHtml")),
        })
    return jobs, True
