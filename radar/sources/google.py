"""Google's own careers search page, which carries its results as JSON inside the HTML. The JSON is not documented.

On 30 December 2026 the robots.txt of www.google.com allowed /about/careers/applications/jobs/results/ but not any
address with a page= parameter, and there was no job sitemap. So only the first 20 results of a search are ever read.
Each location is asked for on its own, and by search term only when it has more than 20 jobs. What a full
page leaves out is named in the note, and the list never counts as complete.
"""
import json
import re
from datetime import datetime, timezone
from urllib.parse import urlencode

from ..http import FetchError
from ..util import html_to_text
from .listing import Listing

RESULTS = "https://www.google.com/about/careers/applications/jobs/results/"
SEARCHES = ["FPGA", "RTL", "ASIC", "verification", "embedded", "firmware", "software engineer"]
LOCATIONS = ["Singapore", "Australia", "Japan", "Malaysia", "Taiwan", "Hong Kong", "South Korea", "New Zealand", "Germany", "Netherlands",
             "United Kingdom", "Ireland", "United States", "Canada"]
_DATA = re.compile(r"AF_initDataCallback\(\{key: 'ds:\d+', hash: '[^']*', data:(.*?), sideChannel: \{\}\}\);</script>", re.S)
_LINK = re.compile(r'jobs/results/((\d+)-[a-z0-9-]+)')
# Positions in Google's unnamed job record.
ID, TITLE, DUTIES, QUALIFICATIONS, PLACES, ABOUT, CREATED, EXTRA = 0, 1, 3, 4, 9, 10, 12, 15


def company_key(company):
    return company.get("slug", "google")


def home(company):
    return RESULTS


def _html(row, index):
    return (row[index] or [None, None])[1] or "" if len(row) > index else ""


def _job(row, links):
    places = row[PLACES] or []
    ext_id = str(row[ID])
    return {
        "ext_id": ext_id,
        "title": row[TITLE].strip(),
        "url": RESULTS + links.get(ext_id, ext_id),
        "path": links.get(ext_id, ext_id),
        "locations": [p[0] for p in places],
        "country_codes": list(dict.fromkeys(p[5] for p in places if len(p) > 5 and p[5])),
        "posted_at": datetime.fromtimestamp(row[CREATED][0], timezone.utc).strftime("%Y-%m-%d") if row[CREATED] else None,
        "description": "\n".join(t for t in (html_to_text(_html(row, i)) for i in (ABOUT, QUALIFICATIONS, DUTIES, EXTRA)) if t),
    }


def parse(page):
    """(jobs on this page, number of jobs the search matched)."""
    links = {number: slug for slug, number in _LINK.findall(page)}
    for block in _DATA.findall(page):
        try:
            data = json.loads(block)
        except ValueError:
            continue
        # The result list is [rows, null, matched, page size]. Other blocks hold the filters.
        if not (isinstance(data, list) and len(data) == 4 and type(data[2]) is int and type(data[3]) is int):
            continue
        rows, total = data[0] or [], data[2]
        if total and not rows:
            break
        try:
            return [_job(row, links) for row in rows], total
        except (AttributeError, IndexError, KeyError, TypeError, ValueError):
            break
    raise FetchError("Google careers: the results page has an unexpected format")


def fetch(company, http, config=None):
    config = config or {}
    searches = config.get("searches") or SEARCHES
    jobs, cut, stopped = {}, [], None

    def read(**query):
        found, total = parse(http.get_text(f"{RESULTS}?{urlencode({**query, 'sort_by': 'date'})}"))
        jobs.update((job["ext_id"], job) for job in found)
        return total > len(found)

    try:
        for location in config.get("locations") or LOCATIONS:
            if read(location=location):
                cut += [f"{location}/{term}" for term in searches if read(q=term, location=location)]
    except FetchError as exc:
        if not jobs:
            raise
        stopped = exc
    note = "Searched by location and term, not the whole board."
    if cut:
        note += f" Only the newest 20 were readable for: {', '.join(cut)}."
    if stopped:
        note += f" Stopped early: {stopped}"
    return Listing(list(jobs.values()), False, note=note)


def describe(company, http, path):
    """Whether a job that no search shows any more is still there. A removed one answers 200 with the words "Job not found."."""
    page = http.get_text(RESULTS + path)
    title = re.search(r"<title>([^<]*)</title>", page)
    if "Job not found." in page:
        raise FetchError("Google careers: the job is gone", 404)
    if not title or not title[1].endswith("Google Careers") or title[1].startswith("Jobs search"):
        raise FetchError("Google careers: the job page has an unexpected format")
    return {"open": True}
