"""Eightfold career sites, read the way the employer's own careers page reads them. The endpoints are not documented.

On 30 December 2026 robots.txt on every tenant checked disallowed / but allowed /careers, /api/apply and /api/pcsx,
which are the only paths used here. company["feed"] says which one a tenant answers:
  pcsx     /api/pcsx/search, the default, ten jobs a page
  apply    /api/apply/v2/jobs, for tenants without the newer page (Netflix)
  sitemap  /careers/sitemap.xml and the public job pages, for tenants whose search answers HTTP 429 (Qualcomm, Microsoft)
"""
import json
import re
from datetime import datetime, timezone
from urllib.parse import quote, unquote, urlsplit
import xml.etree.ElementTree as ET

from ..http import FetchError
from ..util import html_to_text
from .listing import Listing

PAGE = 10  # the site returns ten whatever is asked for
MAX_PAGES = 500
_LD = re.compile(r"<script[^>]*application/ld\+json[^>]*>(.*?)</script>", re.S | re.I)
_JOB = re.compile(r"^/careers/job/(\d+)(?:-(.*))?$")


def paged(read, max_pages):
    """Collect every page. read(offset) returns (jobs, number of rows on the page, the site's total)."""
    jobs, offset, total, note = {}, 0, None, ""
    for _ in range(max_pages):
        try:
            found, rows, total = read(offset)
        except FetchError as exc:
            if not jobs:
                raise
            note = f"Stopped early: {exc}"
            break
        if total and not rows and not jobs:
            raise FetchError(f"the site reports {total} jobs but lists none")
        jobs.update((job["ext_id"], job) for job in found)
        offset += rows
        if not rows or offset >= total:
            break
    else:
        note = f"Stopped after {max_pages} pages."
    return Listing(list(jobs.values()), not note and len(jobs) >= total, reported=total, note=note)


def addresses(text):
    """The addresses in a sitemap."""
    if "<!DOCTYPE" in text[:2000] or "<!ENTITY" in text[:2000]:
        raise FetchError("the sitemap is not a plain sitemap")
    try:
        root = ET.fromstring(text.strip().encode())
    except ET.ParseError:
        raise FetchError("the sitemap could not be read") from None
    return [node.text.strip() for node in root.iter() if node.tag.endswith("}loc") and (node.text or "").strip()]


def posting(page):
    """The schema.org JobPosting that a public job page carries for search engines, in describe() form."""
    for block in _LD.findall(page):
        try:
            data = json.loads(block, strict=False)
        except ValueError:
            continue
        if not isinstance(data, dict) or data.get("@type") != "JobPosting" or not data.get("description"):
            continue
        places, codes = [], []
        spots = data.get("jobLocation") or []
        for spot in spots if isinstance(spots, list) else [spots]:
            address = spot.get("address") if isinstance(spot, dict) else None
            if not isinstance(address, dict):
                continue
            country = address.get("addressCountry") or ""
            country = (country.get("name") or "") if isinstance(country, dict) else country
            if re.fullmatch("[A-Z]{2}", country):
                codes.append(country)
            region = re.sub(rf",\s*{re.escape(country)}$", "", address.get("addressRegion") or "") if country else address.get("addressRegion")
            places.append(", ".join(p for p in (address.get("addressLocality"), region, country) if p))
        title = (data.get("title") or "").strip()
        return {"title": title, "display_title": title, "locations": list(dict.fromkeys(p for p in places if p)),
                "country_codes": list(dict.fromkeys(codes)), "posted_at": (data.get("datePosted") or "")[:10] or None,
                "description": html_to_text(data["description"]),
                "work_mode": "remote" if data.get("jobLocationType") == "TELECOMMUTE" else None, "open": True}
    raise FetchError("the job page holds no job posting data")


def company_key(company):
    return company["domain"].lower()


def home(company):
    return f"https://{company['host']}/careers"


def _date(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%d") if seconds else None


def _mode(item):
    """Nearly every job says "onsite", so that word is not taken as a statement."""
    word = str(item.get("workLocationOption") or item.get("work_location_option") or "").lower()
    return next((m for m in ("hybrid", "remote") if m in word), None)


def _row(item, host):
    ext_id = str(item["id"])
    codes = [str(p).rsplit(",", 1)[-1].strip() for p in item.get("standardizedLocations") or []]
    return {
        "ext_id": ext_id,
        "req_id": str(item.get("displayJobId") or item.get("display_job_id") or "") or None,
        "title": item["name"].strip(),
        "url": f"https://{host}/careers/job/{ext_id}",
        "path": ext_id,
        "locations": [p for p in item.get("locations") or [] if p],
        "country_codes": list(dict.fromkeys(c for c in codes if re.fullmatch("[A-Z]{2}", c))),
        "posted_at": _date(item.get("postedTs") or item.get("t_create")),
        "description": None,
        "work_mode": _mode(item),
    }


def _sitemap(company, http):
    jobs = {}
    for url in addresses(http.get_text(f"{home(company)}/sitemap.xml?domain={company['domain']}")):
        parts = urlsplit(url)
        if not (match := _JOB.match(parts.path)):
            continue
        # The address runs title and place together, so the job page has to settle both.
        words = re.sub(r"[\s_-]+", " ", unquote(match[2] or "")).strip()
        jobs[match[1]] = {"ext_id": match[1], "title": words, "url": f"https://{company['host']}{parts.path}", "path": parts.path, "locations": [],
                          "fallback_locations": [words], "country_codes": [], "posted_at": None, "description": None, "title_from_url": True}
    if not jobs:
        raise FetchError("sitemap.xml lists no jobs")
    return Listing(list(jobs.values()), True, note="Read from the sitemap, which states no total.")


def fetch(company, http, config=None):
    feed, host, domain = company.get("feed", "pcsx"), company["host"], company["domain"]
    if feed == "sitemap":
        return _sitemap(company, http)
    base = f"https://{host}/api/apply/v2/jobs?domain={domain}" if feed == "apply" else f"https://{host}/api/pcsx/search?domain={domain}&query=&location="

    def read(offset):
        data = http.get(f"{base}&start={offset}&num={PAGE}&sort_by=timestamp")
        try:
            data = data if feed == "apply" else data["data"]
            rows = data["positions"]
            return [_row(item, host) for item in rows], len(rows), int(data["count"])
        except (AttributeError, KeyError, TypeError, ValueError):
            raise FetchError(f"{host}: the job list has an unexpected format") from None

    return paged(read, (config or {}).get("max_pages", MAX_PAGES))


def describe(company, http, path):
    host, domain, feed = company["host"], company["domain"], company.get("feed", "pcsx")
    if feed == "sitemap":
        return posting(http.get_text(f"https://{host}{path}"))
    if feed == "apply":
        data = http.get(f"https://{host}/api/apply/v2/jobs/{quote(path)}?domain={domain}")
    else:
        data = http.get(f"https://{host}/api/pcsx/position_details?position_id={quote(path)}&domain={domain}&hl=en")
        data = data.get("data") if isinstance(data, dict) else None
    try:
        row, text = _row(data, host), data.get("jobDescription") or data.get("job_description")
    except (AttributeError, KeyError, TypeError):
        raise FetchError(f"{host}: the job has an unexpected format") from None
    return {**{k: row[k] for k in ("title", "url", "locations", "country_codes", "posted_at", "work_mode")}, "description": html_to_text(text), "open": True}
