"""Personio career sites, read from their documented XML feed: https://developer.personio.de/docs/retrieving-open-job-positions

One request returns every published job. Texts exist per language, so the English feed is read first and the employer's default language fills the gaps.
The career hosts allow everything in robots.txt (30 December 2026).
"""
import re
import xml.etree.ElementTree as ET

from ..geo import PLACES
from ..http import FetchError
from ..util import html_to_text
from ..workmode import normalise
from .listing import Listing

EMPTY = "the feed lists no jobs, check that the employer still uses this board"


def _host(company):
    """`host` is for the boards on jobs.personio.com."""
    return (company.get("host") or f"{company['slug']}.jobs.personio.de").lower()


def company_key(company):
    return company["slug"].lower() if company.get("slug") else _host(company)


def home(company):
    return f"https://{_host(company)}/"


def _office(name, prefixed):
    """(place, country code). With `office_prefix` in the config, "JP-Tokio" is a country code and a place."""
    match = re.match(r"([A-Z]{2})-(.+)", name) if prefixed else None
    if not match or match[1] == "NA" or match[1] not in PLACES:  # NA stands for North America, not Namibia
        return name, None
    return match[2].replace("-", " "), match[1]


def _parse(text, company):
    problem = FetchError(f"{company['name']}: Personio's feed has an unexpected shape")
    if "<!DOCTYPE" in text[:2000] or "<!ENTITY" in text[:2000]:
        raise problem
    try:
        root = ET.fromstring(re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text).strip())
    except ET.ParseError:
        raise problem from None
    if root.tag != "workzag-jobs":
        raise problem
    jobs = {}
    for item in root.iter("position"):
        ext_id, title = (item.findtext("id") or "").strip(), (item.findtext("name") or "").strip()
        if not ext_id or not title:
            raise problem
        offices = list(dict.fromkeys(o.text.strip() for o in (*item.findall("office"), *item.findall("additionalOffices/office")) if o.text and o.text.strip()))
        places = [_office(o, company.get("office_prefix")) for o in offices]
        parts = [f"{(p.findtext('name') or '').strip()}\n{html_to_text(p.findtext('value'))}".strip() for p in item.findall("jobDescriptions/jobDescription")]
        jobs[ext_id] = {
            "ext_id": ext_id,
            "title": title,
            "url": f"{home(company)}job/{ext_id}",
            "locations": [p for p, _ in places],
            "country_codes": list(dict.fromkeys(c for _, c in places if c)),
            "posted_at": (item.findtext("createdAt") or "")[:10] or None,
            "work_mode": next((m for o in offices if (m := normalise(o)) and m != "On-site"), None),
            "description": "\n".join(p for p in parts if p),
        }
    return jobs


def fetch(company, http, config=None):
    jobs = _parse(http.get_text(f"{home(company)}xml?language=en"), company)
    if not jobs or any(not j["description"] for j in jobs.values()):
        for ext_id, job in _parse(http.get_text(f"{home(company)}xml"), company).items():
            mine = jobs.setdefault(ext_id, job)
            mine["description"] = mine["description"] or job["description"]
    return Listing(list(jobs.values()), bool(jobs), note="" if jobs else EMPTY)
