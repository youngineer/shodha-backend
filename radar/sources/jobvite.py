"""Jobvite career sites: the public search pages on jobs.jobvite.com, 50 jobs to a page. Jobvite's own feed needs a key.

robots.txt, 30 December 2026: jobs.jobvite.com has none (404). A slug that does not exist redirects to a support page.
"""
import json
import re

from ..http import FetchError
from ..util import html_to_text
from .listing import Listing

HOST = "https://jobs.jobvite.com"
_ROW = re.compile(r'class="jv-job-list-name">\s*<a href="(/[^"/]+/job/(\w+))[^"]*">(.*?)</a>\s*</td>\s*<td class="jv-job-list-location">(.*?)</td>', re.S)
_TOTAL = re.compile(r'class="jv-pagination-text">\s*[\d,]+\s*-\s*[\d,]+\s+of\s+([\d,]+)')


def company_key(company):
    return company["slug"].lower()


def home(company):
    return f"{HOST}/"


def parse_list(html):
    """(jobs, total)"""
    jobs = {}
    for path, ext_id, title, place in _ROW.findall(html):
        place = re.sub(r"\s+", " ", html_to_text(place))
        jobs[ext_id] = {
            "ext_id": ext_id, "title": re.sub(r"\s+", " ", html_to_text(title)), "url": HOST + path, "path": path,
            # "3 Locations" is a count. The job's page names them.
            "locations": [place] if place and not re.fullmatch(r"\d+ locations?", place, re.I) else [],
            "country_codes": [], "posted_at": None, "description": None,
        }
    total = _TOTAL.search(html)
    return jobs, int(total[1].replace(",", "")) if total else None


def fetch(company, http, config=None):
    jobs, total = {}, None
    for page in range((config or {}).get("max_pages", 40)):
        found, stated = parse_list(http.get_text(f"{HOST}/{company['slug']}/search?p={page}"))
        total = stated if stated is not None else total
        if total is None:
            raise FetchError(f"jobs.jobvite.com/{company['slug']}: no job list with a total")
        new = {k: v for k, v in found.items() if k not in jobs}
        jobs.update(new)
        if len(jobs) >= total or not new:
            break
    return Listing(list(jobs.values()), len(jobs) >= total, total)


def parse_job(html):
    title = re.search(r'<h2 class="jv-header">(.*?)</h2>', html, re.S)
    meta = re.search(r'<p class="jv-job-detail-meta">(.*?)</p>', html, re.S)
    body = re.search(r'<div class="jv-job-detail-description"[^>]*>(.*?)(?:<div class="jv-job-detail-bottom-actions|</article>)', html, re.S)
    if not (title and meta and body):
        raise FetchError("this is not a Jobvite job page")
    parts = [re.sub(r"\s+", " ", html_to_text(p)).strip() for p in re.split(r"<span class=['\"]jv-inline-separator['\"]></span>", meta[1])]
    number = next((p.split(":", 1)[1].strip() for p in parts if p.lower().startswith("req.num")), None)
    posted = None
    for block in re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S):
        try:
            data = json.loads(block, strict=False)
        except ValueError:
            continue
        if isinstance(data, dict) and re.match(r"\d{4}-\d\d-\d\d", str(data.get("datePosted"))):
            posted = data["datePosted"][:10]
    return {
        "title": re.sub(r"\s+", " ", html_to_text(title[1])),
        "locations": [p for p in parts[1:] if p and not p.lower().startswith("req.num")],  # the first part is the department
        "posted_at": posted, "description": html_to_text(re.sub(r"<!--.*?-->", "", body[1], flags=re.S)), "work_mode": None, "open": True,
        **({"req_id": number} if number else {}),
    }


def describe(company, http, path):
    return parse_job(http.get_text(HOST + path))
