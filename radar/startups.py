"""Find a startup's own public job feed from its website.

The VC job boards mostly forbid automated reading (config/vc_boards.json says which), but the jobs on them come from each
startup's own Ashby, Greenhouse or Lever board, and those are public. The address is always read from a link on the
company's own site. It is never guessed.
"""
import re
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import unquote, urljoin, urlsplit

from .http import FetchError, Http

_FEEDS = (
    ("ashby", re.compile(r"(?:jobs|api)\.ashbyhq\.com/(?:posting-api/job-board/)?([\w.%-]+)", re.I)),
    ("greenhouse", re.compile(r"(?:boards|job-boards|boards-api)\.greenhouse\.io/(?:v1/boards/|embed/job_board(?:/js)?/?\?(?:[\w=&;]*?)for=)?(\w+)", re.I)),
    ("lever", re.compile(r"(?:jobs|api)\.lever\.co/(?:v0/postings/)?([\w.-]+)", re.I)),
)
_NOT_A_SLUG = {"embed", "api", "v1", "v0", "js", "_next", "static", "assets", "posting-api", "postings", "favicon.ico", "robots.txt"}
_LINK = re.compile(r"<a\b[^>]*?href=[\"']([^\"'#]+)[\"'][^>]*>(.*?)</a>", re.I | re.S)
_CAREERS = re.compile(r"\b(?:careers?|jobs?|join[- ]?(?:us|the[- ]team|our[- ]team)?|we'?re[- ]hiring|hiring|open[- ](?:roles|positions)|work[- ](?:with|at|for)[- ]us|vacancies)\b", re.I)


def _letters(text):
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def feeds_in(html):
    """(source, slug) pairs linked from a page, in order."""
    text = (html or "").replace("\\/", "/").replace("\\u002F", "/").replace("&amp;", "&")
    found = []
    for source, pattern in _FEEDS:
        for slug in pattern.findall(text):
            slug = unquote(slug).strip(".")
            if slug.lower() not in _NOT_A_SLUG and (source, slug.lower()) not in [(s, x.lower()) for s, x in found]:
                found.append((source, slug))
    return found


def belongs(slug, name, website):
    """Whether a feed's address looks like this company's. A site may also link to a customer's or partner's jobs."""
    slug = _letters(slug)
    domain = _letters((urlsplit(website).hostname or "").removeprefix("www.").rsplit(".", 1)[0])
    return any(len(other) >= 3 and len(slug) >= 3 and (slug.startswith(other) or other.startswith(slug)) for other in (_letters(name), domain))


def find_feed(name, website, http):
    """The company's feed as {"source", "slug"}, or None. Reads its front page and at most two careers pages."""
    pages, seen = [website if "://" in website else f"https://{website}"], set()
    for turn in range(3):
        if turn >= len(pages):
            break
        try:
            html = http.get_text(pages[turn])
        except FetchError:
            if turn == 0:
                return None
            continue
        mine = [f for f in feeds_in(html) if belongs(f[1], name, website)]
        if mine:
            return {"source": mine[0][0], "slug": mine[0][1]}
        if turn:
            continue
        host = (urlsplit(website).hostname or "").removeprefix("www.")
        for href, label in _LINK.findall(html):
            url = urljoin(pages[0], href.strip())
            parts = urlsplit(url)
            if parts.scheme in ("http", "https") and (parts.hostname or "").endswith(host) and url not in seen and _CAREERS.search(
                    f"{parts.path} {re.sub(r'<[^>]+>', ' ', label)[:60]}"):
                seen.add(url)
                pages.append(url)
    return None


def site_http(settings):
    """One quick attempt per page: a site that is slow or says no is left for another day."""
    return Http({**settings["http"], "max_attempts": 1, "timeout_connect": 6, "timeout_read": 12}, obey_robots=True)


def find_feeds(companies, settings):
    """Look up several companies, each a dict with name and website. Every site is a different host, 4 at a time."""
    http = site_http(settings)

    def one(company):
        try:
            return find_feed(company["name"], company["website"], http)
        except Exception:  # one odd site must not stop the others
            return None

    with ThreadPoolExecutor(settings["http"]["parallel_hosts"]) as pool:
        return list(pool.map(one, companies))
