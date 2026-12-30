"""Avature career portals, read from their public search pages. There is no documented public feed, and their sitemaps leave the jobs out.

robots.txt, 30 December 2026 (jobs.siemens.com, jobs.ea.com, recruitment.macquarie.com): the career portal is allowed and only
addresses with "qtvc=" are not. The site fixes the page size, whatever the address asks for.
Some tenants put a bot challenge in front of the search (careers.ibm.com, careers.tsmc.com). Those are left alone.
"""
import re
from datetime import datetime
from html import unescape
from urllib.parse import quote

from ..http import FetchError
from ..util import html_to_text
from ..workmode import normalise
from .listing import Listing

SEARCHES = ("FPGA", "RTL", "ASIC", "verification", "embedded", "firmware", "software engineer")
_LINK = re.compile(r'<a\b[^>]*\bhref="(?P<url>https://[^"]*/JobDetail(?:/[^"?]*/(?P<id>\d+)|/(?P<bare>\d+)|\?jobId=(?P<query>\d+))/?)"[^>]*>(?P<text>.*?)</a>', re.S)
_TOTAL = re.compile(r"\d[\d,.]*\s*-\s*\d[\d,.]*\s+of\s+(\d[\d,.]*)(\+?)")
_PAGING = re.compile(r"[?;&](\w+)RecordsPerPage=(\d+)&(?:amp;)?\1Offset=[1-9]")
_SKIP = re.compile(r"recruiter|contact|e-?mail|phone", re.I)


def company_key(company):
    path = re.sub(r"[^a-z0-9]+", "-", company.get("path", "careers").lower()).strip("-")
    return f"{company['host']}-{path}".lower()


def home(company):
    return f"https://{company['host']}/"


def _search_url(company, term=""):
    return f"https://{company['host']}/{company.get('path', 'careers').strip('/')}/SearchJobs/{quote(term)}"


def _inner(html, start):
    """What the element holds whose opening tag begins at `start`."""
    tag = re.match(r"<(\w+)[^>]*>", html[start:])
    begin, depth = start + tag.end(), 0
    for m in re.finditer(rf"<(/?){tag[1]}\b[^>]*>", html[start:]):
        depth += -1 if m[1] else 1
        if not depth:
            return html[begin:start + m.start()]
    return html[begin:]


def _place(text):
    # Siemens files Taiwan under its ISO name, which would read as two countries.
    text = re.sub(r",?\s*Province of China$", "", re.sub(r"\s+", " ", text).strip()).strip(" ,")
    return "" if re.fullmatch(r"(?:multiple|various) locations?|\d+ locations?", text, re.I) else text


def parse_list(html):
    """(jobs, total, whether the total is only a lower bound, paging prefix and page size or None)"""
    total = _TOTAL.search(html_to_text(html).replace("\n", " "))
    links, jobs = list(_LINK.finditer(html)), {}
    for i, m in enumerate(links):
        ext_id, title = m["id"] or m["bare"] or m["query"], re.sub(r"\s+", " ", html_to_text(m["text"]))
        if ext_id in jobs or not title:
            continue
        after = next((n.start() for n in links[i + 1:] if (n["id"] or n["bare"] or n["query"]) != ext_id), len(html))
        row = html[m.end():after]
        spot = re.search(r'<span class="[^"]*\blist-item-location\b[^"]*"', row)
        places = [_place(html_to_text(_inner(row, spot.start())))] if spot else []
        if not spot and (office := re.search(r'alt="Office Location:?"[^>]*>\s*<p>(.*?)</p>', row, re.S)):  # Macquarie
            places = [re.sub(r" Office$", "", _place(html_to_text(office[1])))]
        sub = re.search(r'<div class="[^"]*__subtitle\b[^"]*"', row)
        jobs[ext_id] = {
            "ext_id": ext_id, "title": title, "url": unescape(m["url"]), "path": unescape(m["url"]).split("/", 3)[3], "locations": [p for p in places if p],
            "fallback_locations": [_place(p) for p in html_to_text(_inner(row, sub.start())).split("•")[:2] if _place(p)] if sub else [],
            "country_codes": [], "posted_at": None, "description": None,
        }
    if not jobs and not (total and int(re.sub(r"\D", "", total[1])) == 0) and "SearchJobs" not in html:
        raise FetchError("this is not an Avature search page")
    paging = _PAGING.search(html)
    return jobs, int(re.sub(r"\D", "", total[1])) if total else None, bool(total and total[2]), (paging[1], int(paging[2])) if paging else None


def _collect(company, http, term, max_pages, first=None):
    """(jobs, total, whether every page was read)"""
    url = _search_url(company, term)
    found, total, capped, paging = first or parse_list(http.get_text(url))
    jobs, pages = dict(found), 1
    while found and paging and (capped or total is None or len(jobs) < total):
        if pages >= max_pages:
            return jobs, total, False
        prefix, size = paging
        found, *_ = parse_list(http.get_text(f"{url.rstrip('/')}/?{prefix}RecordsPerPage={size}&{prefix}Offset={pages * size}"))
        pages += 1
        if not set(found) - set(jobs):
            break
        jobs.update({k: v for k, v in found.items() if k not in jobs})
    return jobs, total, total is not None and not capped and len(jobs) >= total


def fetch(company, http, config=None):
    config = config or {}
    first = parse_list(http.get_text(_search_url(company)))
    if not first[0] and first[1] is None:
        raise FetchError("the search page listed no jobs and no total")
    if not first[2] and not company.get("searches"):
        jobs, total, complete = _collect(company, http, "", config.get("max_pages", 80), first)
        return Listing(list(jobs.values()), complete, total)
    jobs = {}
    for term in company.get("searches") or config.get("searches") or SEARCHES:
        jobs = {**_collect(company, http, term, config.get("max_pages_per_search", 20))[0], **jobs}
    return Listing(list(jobs.values()), False, None, note="search terms only, the site does not state its full total")


def _date(text):
    for form in ("%d-%b-%Y", "%d %b %Y", "%b %d, %Y", "%B %d, %Y", "%d %B %Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text.strip(), form).strftime("%Y-%m-%d")
        except ValueError:
            pass
    return None


def parse_job(html):
    fields, label = [], ""
    for m in re.finditer(r'<div class="[^"]*__view__field__(label|value)\b[^"]*"', html):
        inner = _inner(html, m.start())
        if m[1] == "label":
            label = html_to_text(inner).strip(" :\n")
        else:
            fields.append((label, inner, html_to_text(inner)))
            label = ""
    title = re.search(r'<meta property="og:title" content="([^"]*)"', html)
    if not fields or not title:
        raise FetchError("this is not an Avature job page")
    places, parts, posted, mode = [], [], None, None
    for name, inner, text in fields:
        inline = re.match(r"locations?\s*:\s*(.+)", text, re.I | re.S)
        if inline or re.search(r"\b(?:locations?|city|country)\b", name, re.I) and len(text) < 600:
            places += [_place(p) for p in (inline[1] if inline else text).split("\n")]
        elif re.search(r"\b(?:date|posted)\b", name, re.I):
            posted = posted or _date(text)
        elif re.search(r"\b(?:work mode|work model|remote|workplace)\b", name, re.I) and len(text) < 60:
            mode = normalise(text) or ("On-site" if re.search(r"\b(?:office|on-?site|site) ?only\b", text, re.I) else None)
        elif text and not _SKIP.search(name) and (not name or len(text) >= 200):
            parts.append(text)
    return {"title": re.sub(r"\s+", " ", unescape(unescape(title[1]))).strip(), "locations": list(dict.fromkeys(p for p in places if p)), "posted_at": posted,
            "description": "\n".join(dict.fromkeys(parts)), "work_mode": mode, "open": True}


def describe(company, http, path):
    return parse_job(http.get_text(f"https://{company['host']}/{path.lstrip('/')}"))
