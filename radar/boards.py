"""VC job boards and the list of hiring Y Combinator companies. The boards are in config/vc_boards.json.

A kind is one way of reading a board, so a new board of a known kind needs only a line in the config.
"""
import json
from datetime import timedelta
from urllib.parse import urlsplit

from . import startups
from .dedupe import norm_company
from .http import Http
from .util import iso, load_config

_SEASONS = {"Winter": "W", "Spring": "X", "Summer": "S", "Fall": "F"}


def batch_code(batch):
    """"Winter 2025" as YC writes it: W25."""
    season, _, year = (batch or "").partition(" ")
    return f"{_SEASONS[season]}{year[-2:]}" if season in _SEASONS and year.isdigit() else None


def yc_companies(http, url):
    """Hiring companies from the public yc-oss list, keyed by website host."""
    found = {}
    for item in http.get(url):
        host = (urlsplit(item.get("website") or "").hostname or "").removeprefix("www.")
        if host and item.get("isHiring") and item.get("status") != "Inactive":
            regions = set(item.get("regions") or [])
            found[host] = {"name": item["name"], "website": item["website"], "investors": ["Y Combinator"], "batch": batch_code(item.get("batch")),
                           "about": (item.get("one_liner") or "").strip()[:200],
                           **({"company_type": "Enterprise"} if item.get("status") in ("Public", "Acquired") else {}),
                           # Asia-Pacific, India, hardware and remote companies are looked up first.
                           "first": bool(regions & {"Singapore", "Southeast Asia", "East Asia", "India", "South Asia", "Oceania", "Australia", "Fully Remote"} or
                                         set(item.get("tags") or []) & {"Hardware", "Semiconductors", "Hard Tech", "Robotics"})}
    return found


def find_new_startups(board, storage, settings, now, known_names):
    """Look for the job feeds of a few hiring YC companies we do not know yet. Remembers every answer for 60 days."""
    http = Http(settings["http"], obey_robots=True)
    companies = yc_companies(http, board["url"])
    doc = storage.load_doc("startup_feeds")
    seed = load_config("startups.json")
    seeded = dict.fromkeys(seed["checked_hosts"], seed.get("checked_on") or "")
    feeds = doc.get("feeds", {})
    again = iso(now - timedelta(days=60))
    waiting = [h for h, x in companies.items() if norm_company(x["name"]) not in known_names and max(feeds.get(h, {}).get("checked", ""), seeded.get(h, "")) < again]
    waiting.sort(key=lambda h: not companies[h]["first"])
    picked = waiting[: settings["startups"]["new_sites_per_run"]]
    answers = startups.find_feeds([companies[h] for h in picked], settings)
    for host, feed in zip(picked, answers):
        feeds[host] = {"checked": iso(now), **({**{k: companies[host].get(k) for k in ("name", "investors", "batch", "about", "company_type")}, **feed} if feed else {})}
    storage.save_doc("startup_feeds", {"feeds": feeds})
    found = sum(bool(a) for a in answers)
    return f"{len(companies)} hiring companies listed. Looked at {len(picked)} new websites, {found} have a feed we can read. {len(waiting) - len(picked)} still to look at"
