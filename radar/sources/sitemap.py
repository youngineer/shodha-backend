"""Career sites that name their jobs in a public sitemap and put schema.org JobPosting data on each job's page.

On 30 December 2026 robots.txt allowed both on careers.arm.com, careers.synopsys.com (Radancy sites, which disallow only /search-jobs/) and
jobs.renesas.com. company: host, and sitemap when it is not at /sitemap.xml.
A sitemap states no total, and its addresses give only a rough title, so the job's page has to settle title and place.
"""
import re
from urllib.parse import unquote, urlsplit

from ..http import FetchError
from .eightfold import addresses, posting
from .listing import Listing

_RADANCY = re.compile(r"^/(?:[a-z-]+/)?job/(?P<place>[^/]+)/(?P<title>[^/]+)/\d+/(?P<id>\d+)/?$")
_NUMBERED = re.compile(r"^/job/(?P<title>[^/]+?)-in-(?P<place>[^/]+)-jid-(?P<id>\d+)/?$")


def company_key(company):
    return company["host"].lower()


def home(company):
    return f"https://{company['host']}/"


def _words(slug):
    return re.sub(r"[\s_-]+", " ", unquote(slug)).strip()


def fetch(company, http, config=None):
    jobs = {}
    for url in addresses(http.get_text(home(company) + company.get("sitemap", "sitemap.xml"))):
        parts = urlsplit(url)
        match = parts.hostname == company["host"] and (_RADANCY.match(parts.path) or _NUMBERED.match(parts.path))
        if match:
            jobs[match["id"]] = {"ext_id": match["id"], "title": _words(match["title"]), "url": url, "path": parts.path, "locations": [],
                                 "fallback_locations": [_words(match["place"])], "country_codes": [], "posted_at": None, "description": None, "title_from_url": True}
    if not jobs:
        raise FetchError(f"{company['host']}: the sitemap lists no jobs")
    return Listing(list(jobs.values()), True, note="Read from the sitemap, which states no total.")


def describe(company, http, path):
    return posting(http.get_text(f"https://{company['host']}{path}"))
