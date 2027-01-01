"""SmartRecruiters' documented Posting API: https://developers.smartrecruiters.com/docs/posting-api

On 24 December 2026 the API host's robots.txt allowed only LinkedIn, so Http refuses these requests.
This adapter starts working by itself if that changes.
"""
from ..http import FetchError
from ..util import html_to_text
from .listing import Listing

PAGE = 100
SECTIONS = ("companyDescription", "jobDescription", "qualifications", "additionalInformation")


def _base(company):
    return f"https://api.smartrecruiters.com/v1/companies/{company['slug']}/postings"


def _place(location):
    text = ", ".join(p for p in (location.get("city"), location.get("region")) if p)
    return text, (location.get("country") or "").upper()


def fetch(company, http, config):
    jobs, offset = {}, 0
    for _ in range(config["max_pages"]):
        data = http.get(f"{_base(company)}?limit={PAGE}&offset={offset}")
        if not isinstance(data, dict) or not isinstance(data.get("content"), list):
            raise FetchError(f"{company['name']}: SmartRecruiters' list has an unexpected shape")
        items = data["content"]
        for item in items:
            place, country = _place(item.get("location") or {})
            jobs[str(item["id"])] = {
                "ext_id": str(item["id"]),
                "title": (item.get("name") or "").strip(),
                "url": f"https://jobs.smartrecruiters.com/{company['slug']}/{item['id']}",
                "path": str(item["id"]),
                "locations": [place] if place else [],
                "country_codes": [country] if country else [],
                "posted_at": (item.get("releasedDate") or "")[:10] or None,
                "description": None,
                "work_mode": next((m for m in ("hybrid", "remote") if (item.get("location") or {}).get(m)), None),
            }
        offset += len(items)
        if not items or offset >= int(data.get("totalFound") or 0):
            return Listing(list(jobs.values()), True, None if jobs else int(data.get("totalFound") or 0))
    return list(jobs.values()), False


def describe(company, http, path):
    data = http.get(f"{_base(company)}/{path}")
    sections = (data.get("jobAd") or {}).get("sections") or {}
    parts = []
    for name in SECTIONS:
        section = sections.get(name) or {}
        if section.get("text"):
            parts.append(f"{section.get('title') or ''}\n{html_to_text(section['text'])}".strip())
    return {"description": "\n".join(parts), "locations": [], "posted_at": (data.get("releasedDate") or "")[:10] or None,
            "url": data.get("postingUrl"), "open": data.get("active") is not False}
