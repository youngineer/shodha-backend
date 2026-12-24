"""Merge the same job seen through different sources."""
import re
from urllib.parse import urlsplit

_SUFFIX = re.compile(
    r"\b(?:inc|incorporated|llc|ltd|limited|corp|corporation|co|company|pte|pty|plc|gmbh|ag|bv|b v|nv|sa|kk|k k|sdn bhd|sdn|bhd|holdings?|group|"
    r"semiconductors?|technolog(?:y|ies)|trading|international|asia pacific|singapore|malaysia|australia|japan|taiwan|india|hong kong|korea|m)\b")


def norm_company(name):
    text = re.sub(r"[^\w\s]", " ", (name or "").lower())
    short = re.sub(r"\s+", " ", _SUFFIX.sub(" ", text)).strip()
    return short or re.sub(r"\s+", " ", text).strip()


def norm_title(title):
    text = (title or "").lower().replace("sr.", "senior").replace("jr.", "junior")
    text = re.sub(r"\((?:m/w/d|f/m/d|m/f/d|all genders?)[^)]*\)", " ", text)
    text = re.sub(r"\bsr\b", "senior", re.sub(r"\bjr\b", "junior", text))
    return " ".join(sorted(re.sub(r"[^\w+#]+", " ", text).split()))


def norm_url(url):
    parts = urlsplit(url or "")
    greenhouse = re.search(r"\bgh_jid=(\d+)", parts.query)
    if greenhouse:
        return f"gh_jid={greenhouse[1]}"  # employers show every Greenhouse job on one page, told apart by this number
    host = (parts.hostname or "").removeprefix("www.")
    path = re.sub(r"/(?:apply|application|job-boards|en-US)\b", "", parts.path, flags=re.I).rstrip("/").lower()
    return f"{host}{path}" if path else ""


def _posting_ids(url):
    """Long ids that identify a posting on any host, such as Greenhouse numbers and UUIDs."""
    return set(re.findall(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}|(?<!\d)\d{7,}(?!\d)", (url or "").lower()))


def _same_place(a, b):
    if not a.get("country") or not b.get("country"):
        return True
    if not set(a["countries"]) & set(b["countries"]):
        return False
    return not a.get("city") or not b.get("city") or a["city"] == b["city"] or len(a["locations"]) > 1 or len(b["locations"]) > 1


AGGREGATORS = ("a16z", "jsearch")  # they repeat jobs from employers' own feeds. The better one comes first
_RANK = {name: n for n, name in enumerate(AGGREGATORS, 1)}
_PAY = ("salary_raw", "salary_min", "salary_max", "salary_currency", "salary_period", "salary_usd_annual_est")


def _fold(kept, copy):
    """Add what the second listing knows and the first does not. The employer's own feed is never overruled."""
    kept["sources"] = sorted(set(kept["sources"]) | {copy["source"]})
    kept["first_seen"] = min(kept["first_seen"], copy["first_seen"])
    tags = [*(kept.get("investor_tags") or []), *(copy.get("investor_tags") or [])]
    kept["investor_tags"] = list(dict.fromkeys(tags))
    if not kept.get("salary_raw") and copy.get("salary_raw"):
        kept.update({k: copy.get(k) for k in _PAY})
    if kept.get("work_mode", "Unspecified") == "Unspecified" and copy.get("work_mode", "Unspecified") != "Unspecified":
        kept.update({k: copy.get(k) for k in ("work_mode", "work_mode_basis", "remote_scope")})
    for name in ("company_type", "batch", "about", "posted_at"):
        if not kept.get(name) and copy.get(name):
            kept[name] = copy[name]


def listing_keys(job):
    """What identifies one posting wherever it is listed."""
    return _posting_ids(job["url"]) | ({norm_url(job["url"])} - {""})


def merge(jobs):
    """Return the jobs with cross-source duplicates folded in.

    Employer feeds win over aggregators, and among copies a direct employer link wins. Pay, work mode and investor tags are
    kept from whichever listing has them.
    Two postings from the same employer feed are never merged: they are separate openings.
    """
    ranked = sorted(jobs, key=lambda j: (_RANK.get(j["source"], 0), not j.get("direct_link", True), j["first_seen"], j["id"]))
    kept, by_url, by_posting, by_name = [], {}, {}, {}
    for job in ranked:
        name_key = (norm_company(job["company"]), norm_title(job["title"]))
        match = None
        if job["source"] in AGGREGATORS:
            match = by_url.get(norm_url(job["url"])) if norm_url(job["url"]) else None
            if not match:
                match = next((by_posting[p] for p in _posting_ids(job["url"]) if p in by_posting), None)
            if not match:
                match = next((k for k in by_name.get(name_key, []) if _same_place(k, job) and (job["source"] != "a16z" or k["source"] != "a16z")), None)
        if match:
            _fold(match, job)
            continue
        job = {**job, "sources": [job["source"]]}
        kept.append(job)
        if norm_url(job["url"]):
            by_url.setdefault(norm_url(job["url"]), job)
        for posting in _posting_ids(job["url"]):
            by_posting.setdefault(posting, job)
        by_name.setdefault(name_key, []).append(job)
    return kept
