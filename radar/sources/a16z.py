"""a16z's job board: one page per portfolio company, with the jobs as data inside the page.

robots.txt allows the whole host. A page holds the first 25 jobs, so companies whose own feed we already read are skipped
and the rest take turns.
"""
import json
import re

from ..http import FetchError, LaneStopped, RobotsDenied
from ..pay import make, period_of

_CHUNK = re.compile(r'self\.__next_f\.push\(\[1,"(.*?)"\]\)</script>', re.S)

NOT_STARTUPS = ("IPO", "SPAC", "M&A")  # listed on a stock exchange or bought


def parse_page(html):
    """(jobs, total) from one company page."""
    text = "".join(json.loads(f'"{chunk}"') for chunk in _CHUNK.findall(html))
    decoder, jobs, at = json.JSONDecoder(), [], 0
    while (at := text.find('"ats_posting_id"', at)) >= 0:
        try:
            item, end = decoder.raw_decode(text[text.rfind("{", 0, at):])
        except ValueError:
            at += 1
            continue
        jobs.append({k: v[1:] if isinstance(v, str) and v.startswith("$$") else v for k, v in item.items()})  # "$$" is an escaped "$" there
        at += 1
    total = re.search(r'"total":(\d+),"countKind"', text)
    return jobs, int(total[1]) if total else len(jobs)


def raw_job(item):
    places = [p["label"] for p in item.get("normalized_locations") or [] if p.get("label")] or item.get("locations") or [item.get("location") or ""]
    stage = item.get("company_stage")
    return {
        "ext_id": str(item["id"]),
        "company": item["company_name"],
        "board_company": item["company_slug"],
        "title": (item.get("title") or "").strip(),
        "url": item.get("apply_url"),
        "locations": [p for p in places if p],
        "country_codes": [],
        "posted_at": (item.get("posted_at") or "")[:10] or None,
        "description": None,
        "work_mode": item.get("workplace_type") or ("hybrid" if item.get("hybrid") else "remote" if item.get("remote") else None),
        "salary": make(item.get("salary_min"), item.get("salary_max"), item.get("salary_currency"), period_of(item.get("salary_period")), item.get("compensation_summary")),
        "about": stage and f"Funding stage: {stage}",
        "company_type": "Enterprise" if stage in NOT_STARTUPS else "Startup / VC-Backed",
    }


def fetch(board, http, config, known, turn):
    """Read the next companies in line. known(name) says whether their own feed is read already.

    Returns (raw jobs, slugs read in full, next turn, note).
    """
    sitemap = http.get_text(f"{board['url']}/sitemap.xml")
    slugs = [s for s in dict.fromkeys(re.findall(r"/jobs/([\w.-]+)</loc>", sitemap)) if not known(s)]
    if not slugs:
        raise FetchError("the sitemap lists no companies")
    turn %= len(slugs)
    picked = (slugs[turn:] + slugs[:turn])[: config["companies_per_run"]]
    jobs, read, failed = [], set(), 0
    for i, slug in enumerate(picked):
        try:
            items, total = parse_page(http.get_text(f"{board['url']}/jobs/{slug}"))
        except (LaneStopped, RobotsDenied):
            picked = picked[:i]
            break
        except (FetchError, ValueError):
            failed += 1
            if failed >= 5 and not jobs:
                raise FetchError("the company pages could not be read") from None
            continue
        jobs += [raw_job(item) for item in items if item.get("active") is not False and item.get("company_slug") == slug]
        if len(items) >= total:
            read.add(slug)
    return jobs, read, turn + len(picked), f"read {len(picked) - failed} of {len(slugs)} companies this time" + (f", {failed} pages failed" if failed else "")
