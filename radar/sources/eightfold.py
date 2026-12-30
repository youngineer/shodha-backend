"""Eightfold career sites, read the way the employer's own careers page reads them. The endpoints are not documented.

On 30 December 2026 robots.txt on every tenant checked disallowed / but allowed /careers, /api/apply and /api/pcsx,
which are the only paths used here. company["feed"] says which one a tenant answers:
  pcsx     /api/pcsx/search, the default, ten jobs a page
  apply    /api/apply/v2/jobs, for tenants without the newer page (Netflix)
  sitemap  /careers/sitemap.xml and the public job pages, for tenants whose search answers HTTP 429 (Qualcomm, Microsoft)

AWS WAF guards every tenant and counts one caller's requests across all of them, so they share one slow lane, see http.py.
The search has no job texts. The public job page has the text too, but is about 40 times the size of position_details.
"""
import json
import re
from datetime import datetime, timezone
from urllib.parse import quote, unquote, urlsplit
import xml.etree.ElementTree as ET

from ..http import FetchError, LaneStopped
from ..tenants import Board
from ..util import html_to_text
from .listing import Listing, too_few

PAGE = 10  # the site returns ten whatever is asked for
MAX_PAGES = 500
SAVE_EVERY = 10  # pages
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


def entries(text):
    """(address, day of the last change) for each entry of a sitemap."""
    if "<!DOCTYPE" in text[:2000] or "<!ENTITY" in text[:2000]:
        raise FetchError("the sitemap is not a plain sitemap")
    try:
        root = ET.fromstring(text.strip().encode())
    except ET.ParseError:
        raise FetchError("the sitemap could not be read") from None
    found = ({child.tag.rsplit("}", 1)[-1]: (child.text or "").strip() for child in node} for node in root)
    return [(x["loc"], x.get("lastmod", "")[:10] or None) for x in found if x.get("loc")]


def addresses(text):
    """The addresses in a sitemap."""
    return [url for url, _ in entries(text)]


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
    for url, changed in entries(http.get_text(f"{home(company)}/sitemap.xml?domain={company['domain']}")):
        parts = urlsplit(url)
        if not (match := _JOB.match(parts.path)):
            continue
        # The address runs title and place together, so the job page has to settle both.
        words = re.sub(r"[\s_-]+", " ", unquote(match[2] or "")).strip()
        jobs[match[1]] = {"ext_id": match[1], "title": words, "url": f"https://{company['host']}{parts.path}", "path": parts.path, "locations": [],
                          "fallback_locations": [words], "country_codes": [], "posted_at": None, "changed_at": changed, "description": None, "title_from_url": True}
    if not jobs:
        raise FetchError("sitemap.xml lists no jobs")
    return Listing(list(jobs.values()), True, note="Read from the sitemap, which states no total.")


def _headers(company, page=""):
    return {"Referer": f"{home(company)}{page}", "Accept-Language": "en"}


def _open_site(company, http):
    """Visit the careers page first, for the ordinary session cookies."""
    try:
        http.get_text(home(company))
    except LaneStopped:
        raise
    except FetchError:
        pass  # the job list says itself whether it can be read


def _page(company, http, offset):
    host, domain, old = company["host"], company["domain"], company.get("feed") == "apply"
    base = f"https://{host}/api/apply/v2/jobs?domain={domain}" if old else f"https://{host}/api/pcsx/search?domain={domain}&query=&location="
    data = http.get(f"{base}&start={offset}&num={PAGE}&sort_by=timestamp", headers=_headers(company))
    try:
        data = data if old else data["data"]
        return [_row(item, host) for item in data["positions"]], len(data["positions"]), int(data["count"])
    except (AttributeError, KeyError, TypeError, ValueError):
        raise FetchError(f"{host}: the job list has an unexpected format") from None


def _read(company, http, max_pages, board, state):
    """Read the list, newest first, from where the last run stopped. Returns why it ended early, or an empty text.

    A short check ends at the first page without a new posting, as long as the dates run from new to old.
    """
    offset, last = max(0, state["offset"] - PAGE), "9"  # postings move up when others close, so one page is read again
    for number in range(max_pages):
        if board.out_of_time():
            return "time for this run used"
        try:
            found, count, state["total"] = _page(company, http, offset)
        except FetchError as exc:
            if not number:
                raise
            return str(exc)
        if state["total"] and not count and not state["rows"]:
            raise FetchError(f"the site reports {state['total']} jobs but lists none")
        state["rows"].update((job["ext_id"], job) for job in found)
        offset += count
        state["offset"] = offset
        if not count or offset >= state["total"]:
            return ""
        if not state["full"]:
            days = [job["posted_at"] or "" for job in found]
            if days != sorted(days, reverse=True) or days[0] > last:
                state["full"] = True
            elif all(job["ext_id"] in board.ids for job in found):
                return ""
            last = days[-1]
        if number % SAVE_EVERY == SAVE_EVERY - 1:
            board.save()
    return f"stopped after {max_pages} pages"


def fetch(company, http, config=None, board=None):
    """`board` remembers the reading between runs. Without one, everything is read now."""
    _open_site(company, http)
    if company.get("feed") == "sitemap":
        return _sitemap(company, http)
    board = board or Board()
    state = board.begin()
    problem = _read(company, http, (config or {}).get("max_pages", MAX_PAGES), board, state)
    rows, full, total = state["rows"], state["full"], state.get("total")
    known = rows if full and not problem else {**board.waiting, **rows}
    if problem:
        board.save()
        return Listing(list(known.values()), False, total, True, f"{problem}. {len(rows)} of {total} postings read so far, the next run continues there", partial=True)
    short = full and too_few(len(rows), total)

    def done(waiting=()):
        """The new postings count as known only now that they are saved."""
        board.finish(list(rows), full and not short, {k: known[k] for k in waiting if k in known})

    note = f"the site says {total} jobs but its pages held {len(rows)}" if short else "" if full else "new postings only"
    return Listing(list(known.values()), full and len(rows) >= total, total, not full, note, partial=short, done=done)


def describe(company, http, path):
    host, domain, feed = company["host"], company["domain"], company.get("feed", "pcsx")
    if feed == "sitemap":
        return posting(http.get_text(f"https://{host}{path}", headers=_headers(company)))
    if feed == "apply":
        data = http.get(f"https://{host}/api/apply/v2/jobs/{quote(path)}?domain={domain}", headers=_headers(company, f"/job/{path}"))
    else:
        data = http.get(f"https://{host}/api/pcsx/position_details?position_id={quote(path)}&domain={domain}&hl=en", headers=_headers(company, f"/job/{path}"))
        data = data.get("data") if isinstance(data, dict) else None
    try:
        row, text = _row(data, host), data.get("jobDescription") or data.get("job_description")
    except (AttributeError, KeyError, TypeError):
        raise FetchError(f"{host}: the job has an unexpected format") from None
    return {**{k: row[k] for k in ("title", "url", "locations", "country_codes", "posted_at", "work_mode")}, "description": html_to_text(text), "open": True}
