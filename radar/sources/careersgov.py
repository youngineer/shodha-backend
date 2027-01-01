"""Careers@Gov, the Singapore government's job site: GovTech, CSIT, DSTA, HTX and other agencies.

Its front page carries every open job as data. robots.txt, 30 December 2026: / is allowed, /api/ and ?s= searches are not.
Job pages answered 403 to this client that day, so they are not requested. The text of a job is therefore only what the list says about it.
"""
import json
import re
from datetime import datetime, timedelta, timezone

from ..http import FetchError
from .listing import Listing

HOME = "https://jobs.careers.gov.sg/"
SINGAPORE = timezone(timedelta(hours=8))
_CLOSES = re.compile(r"^Closes: (\d{4}-\d\d-\d\d)$", re.M)
_CHUNK = re.compile(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)', re.S)


def company_key(company):
    return "careersgov"


def home(company):
    return HOME


def _day(ms, zone=timezone.utc):
    try:
        return datetime.fromtimestamp(ms / 1000, zone).strftime("%Y-%m-%d")
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _last_day(ms):
    """The last day in Singapore on which one can apply. A job that closes at midnight is open until the end of the day before."""
    return _day(ms - 1, SINGAPORE) if isinstance(ms, (int, float)) else None


def closed_by_date(job, now):
    """Whether the closing date that the list gave for a saved job has passed in Singapore."""
    last = _CLOSES.search(job.get("excerpt") or "")
    return bool(last) and last[1] < now.astimezone(SINGAPORE).strftime("%Y-%m-%d")


def _said(value):
    return value if isinstance(value, str) and value != "$undefined" else ""


def _years(levels):
    """ ["1 - 3 years", "4 - 6 years"] means one year is enough, so the lowest is stated first and the word years only once. """
    bands = [re.sub(r" years?$", "", level) for level in levels or []]
    lows = [int(m[0]) for b in bands if (m := re.search(r"\d+", b))]
    return f"{min(lows)}+ years of experience (levels: {', '.join(bands)})" if lows else ""


def _job(item):
    closes = _last_day(item.get("closingTimestamp"))
    lines = [f"Agency: {item['agency']}", _said(item.get("department")) and f"Department: {item['department']}",
             _said(item.get("employmentType")) and f"Employment: {item['employmentType']}",
             _years(item.get("experienceLevels")),
             closes and closes < "2100" and f"Closes: {closes}", _said(item.get("oneLinerDesc")), "The full text is on the job's own page."]
    return {
        "ext_id": f"{item['jobSource']}-{item['id']}".replace("/", "-"), "title": f"{item['name'].strip()} | {item['agency']}",
        "url": f"{HOME}jobs/{item['jobSource']}/{item['id']}", "locations": ["Singapore"], "country_codes": ["SG"],
        "posted_at": _day(item.get("activityTimestamp")), "description": "\n".join(filter(None, lines)),
    }


def parse_page(html):
    try:
        text = "".join(json.loads(c) for c in _CHUNK.findall(html))
        at = text.index('"jobs":[{"id"') + len('"jobs":')
        items, _ = json.JSONDecoder().raw_decode(text[at:])
        jobs = {j["ext_id"]: j for j in map(_job, items)}
    except (KeyError, TypeError, ValueError, AttributeError):
        raise FetchError("jobs.careers.gov.sg: the front page no longer carries the job list") from None
    return list(jobs.values())


def fetch(company, http, config=None):
    jobs = parse_page(http.get_text(HOME))
    return Listing(jobs, True, len(jobs), note="job texts are not read, the site refuses its job pages")
