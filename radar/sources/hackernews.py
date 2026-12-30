"""Hacker News "Ask HN: Who is hiring?", a monthly thread in which employers post their own openings. Used to find new employers.

Documented, no key: https://github.com/HackerNews/API ("we're making the public Hacker News data available",
"There is currently no rate limit") for the thread and its comment ids, and https://hn.algolia.com/api for all texts in one request.
robots.txt, 30 December 2026: hacker-news.firebaseio.com allows /*.json, hn.algolia.com has none. news.ycombinator.com is never requested.
One comment is one raw job, because employers list several roles in a comment in no fixed form.
"""
import re
from datetime import datetime, timezone

from ..dedupe import UNKNOWN_EMPLOYER
from ..geo import find_places
from ..http import FetchError
from ..util import html_to_text
from .listing import Listing

API = "https://hacker-news.firebaseio.com/v0"
TEXTS = "https://hn.algolia.com/api/v1/items"

_LINK = re.compile(r'<a\s[^>]*?href="([^"]+)"[^>]*>.*?</a>', re.I | re.S)
_URL = re.compile(r"https?://[^\s|<>()\"]+")
_MODE = re.compile(r"\b(?:remote|hybrid|on-?site|in[- ](?:person|office)|anywhere|worldwide)\b", re.I)
_ROLE = re.compile(r"engineer|develop|\broles?\b|positions?\b|scientist|architect|program+er|designer|manager|analyst|research|\blead\b|\bhead of\b|founding|full[- ]?stack|"
                   r"back-?end|front-?end|devops|\b(?:SREs?|SWEs?|SDET|QA|CTO|FDE|FPGA|ASIC|RTL|ML|PM)\b|firmware|embedded|administrator|consultant|technician|specialist", re.I)
_TERMS = re.compile(r"full[- ]?time|part[- ]?time|contract|\binterns?\b|\bvisa\b|equity|salary|[$€£¥₹]\s?\d|\d\s?k\b", re.I)
_JOB_FIRST = re.compile(r"\b(?:engineers?|developers?|scientist|manager|designer)\b", re.I)
_OTHER_BOARD = re.compile(r"//(?:[\w-]+\.)*(?:linkedin|indeed|glassdoor|ycombinator)\.com\b", re.I)
_JOB_LINK = re.compile(r"career|jobs?\b|hiring|apply|join|position|greenhouse|lever\.co|ashby|workable|recruit|teamtailor|personio|smartrecruiters", re.I)


def company_key(company):
    return company.get("slug") or "who-is-hiring"


def home(company):
    return "https://hacker-news.firebaseio.com/"


def _threads(http, count):
    submitted = _dict(http.get(f"{API}/user/whoishiring.json"), "submitted")["submitted"]
    found = []
    for item_id in submitted[:count * 3 + 3]:  # the account also posts "Who wants to be hired?" and "Freelancer?"
        item = _dict(http.get(f"{API}/item/{item_id}.json"), "title")
        if re.match(r"Ask HN: Who is hiring\?", item["title"]):
            found.append(item)
            if len(found) == count:
                break
    if not found:
        raise FetchError("Hacker News: no hiring thread found")
    return found


def _dict(data, key):
    if not isinstance(data, dict) or key not in data:
        raise FetchError(f"Hacker News: unexpected response, no {key}")
    return data


def _header(text):
    """The parts of the line that names the employer. Normally the first, sometimes one of the next two."""
    for line in text.split("\n")[:3]:
        for separator in (r"\s*\|\s*", r"\s+(?:--|[–—-])\s+"):
            parts = [p for p in re.split(separator, line) if p.strip()]
            if len(parts) > 1:
                return parts
    return []


def _clean(part):
    return re.sub(r"\(\s*\)", "", _URL.sub("", part)).strip(" *:,;-–—")


def parse(comment_id, raw, posted_at):
    """A raw job, or None when the comment does not look like a posting."""
    text = html_to_text(_LINK.sub(lambda m: m.group(1), raw or ""))
    parts = _header(text)
    company = re.sub(r"\s*\(.*?\)", "", _clean(parts[0])).strip() if parts else ""
    if not company:
        return None
    roles, places, rest = [], [], []
    for part in filter(None, map(_clean, parts[1:])):
        role = _ROLE.search(part) and len(part) <= 200
        place = len(part) <= 120 and (_MODE.search(part) or (find_places([part]) and not _TERMS.search(part)))
        if role:
            roles.append(part)
        if place:
            places.append(part)
        if not (role or place or _TERMS.search(part)):
            rest.append(part)
    if len(company) > 80:  # a sentence, not a name
        company = UNKNOWN_EMPLOYER
    if not roles and _JOB_FIRST.search(company):  # "Engineer | Employer | Place"
        roles, company = [company], rest[0] if rest and len(rest[0]) <= 60 else UNKNOWN_EMPLOYER
    links = [u for u in (u.rstrip(".,;:") for u in _URL.findall(text)) if not _OTHER_BOARD.search(u)]
    permalink = f"https://news.ycombinator.com/item?id={comment_id}"
    return {
        "ext_id": str(comment_id),
        "company": company,
        "title": (", ".join(roles) or "Multiple roles")[:200],
        "url": next((u for u in links if _JOB_LINK.search(u)), permalink),
        "board_url": permalink,
        "company_url": links[0] if links else None,
        "locations": places,
        "country_codes": [],
        "posted_at": posted_at,
        "description": text,
    }


def _day(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%d") if seconds else None


def fetch(company, http, config=None):
    config = config or {}
    lookups = config.get("max_lookups", 800)
    jobs, skipped, unread = {}, 0, 0
    for thread in _threads(http, config.get("threads", 2)):
        kids = _dict(thread, "kids")["kids"]
        try:
            children = _dict(http.get(f"{TEXTS}/{thread['id']}"), "children")["children"]
        except FetchError:
            children = []  # the official API below has every text too, one request each
        texts = {c["id"]: (c.get("text"), (c.get("created_at") or "")[:10] or None) for c in children if c.get("id") and c.get("text")}
        for kid in kids:
            if kid not in texts:  # deleted, hidden, or not in the search index yet
                if lookups <= 0:
                    unread += 1
                    continue
                lookups -= 1
                try:
                    item = http.get(f"{API}/item/{kid}.json") or {}
                except FetchError:
                    unread += 1
                    continue
                if item.get("deleted") or item.get("dead") or not item.get("text"):
                    continue
                texts[kid] = item["text"], _day(item.get("time"))
            job = parse(kid, *texts[kid])
            if job:
                jobs[job["ext_id"]] = job
            else:
                skipped += 1
    if not jobs:
        raise FetchError("Hacker News: no comment could be read as a posting")
    note = f"{skipped} comments without an employer line left out" + (f", {unread} not read" if unread else "")
    return Listing(list(jobs.values()), not unread, None, note=note)
