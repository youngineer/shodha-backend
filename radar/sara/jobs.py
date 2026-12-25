"""Find the job a dossier is about, and its full text."""
import difflib
import re

from ..classify import classify
from ..dedupe import AGGREGATORS, listing_keys
from ..http import FetchError, Http
from ..pipeline import company_facts, employers
from ..sources import ADAPTERS, company_id
from ..util import load_config

FULL_TEXT = 600  # shorter texts are teasers, not descriptions
_HARDWARE = ("FPGA/RTL", "ASIC/Verification", "Embedded/Firmware")
_TRADING = re.compile(r"\b(?:low[- ]latency|high[- ]frequency|market[- ]making|market maker|trading (?:systems?|firm|desk|strateg\w+)|proprietary trading|quant(?:itative)? trad\w+)\b", re.I)


def _words(text):
    return re.findall(r"[\w+#]+", (text or "").lower())


def _order(job):
    """Open jobs first, then the employer's own listing before copies of it on job boards."""
    return bool(job["closed_at"]), job["id"].startswith(AGGREGATORS)


def search(index, query):
    """The jobs that a job id, an address or some words of company and title point to, best first."""
    query = query.strip()
    if exact := [j for j in index if j["id"] == query]:
        return exact
    if re.match(r"https?://", query, re.I):
        wanted = listing_keys({"url": query})
        return sorted((j for j in index if wanted & listing_keys(j)), key=_order)[:1]
    words = _words(query)
    texts = [(j, _words(j["company"]), _words(f"{j['title']} {j['city'] or ''} {j['country'] or ''} {j['track']}")) for j in index]
    vocabulary = {w for _, company, rest in texts for w in (*company, *rest)}
    fixed = [w if any(v.startswith(w) for v in vocabulary) else next(iter(difflib.get_close_matches(w, vocabulary, 1, 0.75)), w) for w in words]
    found = [(j, company) for j, company, rest in texts if words and all(any(v.startswith(w) for v in (*company, *rest)) for w in fixed)]
    direct = set().union(*(listing_keys(j) for j, _ in found if not j["id"].startswith(AGGREGATORS)))
    found = [j for j, _ in sorted(found, key=lambda f: f[0]["first_seen"] or "", reverse=True) if not (j["id"].startswith(AGGREGATORS) and direct & listing_keys(j))]
    return sorted(found, key=lambda j: (*_order(j), not any(w in _words(j["company"]) for w in fixed), len(_words(j["title"]))))


def load(storage, job_id):
    """The stored record, with the full description when it was kept."""
    cid, ext_id = job_id.split(":", 1)
    job = storage.load_company(cid)["jobs"][ext_id]
    return {**job, "description": (storage.load_descriptions(cid).get(ext_id) or {}).get("description") or ""}


def fetch_text(storage, job, settings, http=None):
    """Read the posting from the employer's feed again, because most descriptions are stored only as an excerpt. Returns (text, note)."""
    cid, ext_id = job["id"].split(":", 1)
    company = next((c for c in employers(storage) if company_id(c) == cid), None)
    if not company:
        return "", "it was found on a job board that shodha does not read again"
    http = http or Http({**settings["http"], "max_attempts": 2}, obey_robots=True)
    adapter = ADAPTERS[company["source"]]
    try:
        if hasattr(adapter, "describe"):
            return (adapter.describe(company, http, job["path"])["description"] or "", "") if job.get("path") else ("", "the address of its text is not known")
        found = next((j for j in adapter.fetch(company, http, settings.get(company["source"]))[0] if j["ext_id"] == ext_id), None)
    except FetchError as exc:
        return "", str(exc)
    return (found["description"] or "", "") if found else ("", "the employer no longer lists it")


def full_text(storage, job, app, settings, http=None):
    """The longest honest version of the posting. Returns (text, note), with a note when only a part is available."""
    if len(job["description"]) >= FULL_TEXT:
        return job["description"], ""
    # What setu saved when the application was sent is the version the employer judged it against.
    if app and app["match"] == "listing" and len(app["job_description"] or "") >= FULL_TEXT:
        return app["job_description"], ""
    if job.get("desc_complete") and len(job.get("excerpt") or "") >= FULL_TEXT and not job["excerpt"].endswith("…"):
        return job["excerpt"], ""
    text, problem = fetch_text(storage, job, settings, http)
    if len(text) > len(job.get("excerpt") or ""):
        return text, ""
    return job.get("excerpt") or "", f"Only the stored excerpt of the posting was used: {problem or 'the feed has no longer text'}."


def by_hand(company, title, description, url=""):
    """A job shodha never saw, read with the same rules as the others."""
    facts = classify(title, description) or {"track": "Software", "level": "Mid", "level_basis": "assumed", "skills": []}
    known = next((c for c in load_config("companies.json")["companies"] if c["name"].lower() == company.lower()), None)
    return {"id": "", "company": company, "title": title, "url": url, "description": description, **facts, **(company_facts(known) if known else {})}


def track_of(job, app=None):
    """fpga, swe or hft. The track setu used for this very listing counts first."""
    if app and app["match"] == "listing":
        for name, known in (("fpga", "fpga_rtl"), ("swe", "swe_general"), ("hft", "hft_systems")):
            if app["detected_track"] == known:
                return name
    if job["track"] in _HARDWARE:
        return "fpga"
    return "hft" if job.get("company_type") == "HFT / Quant" or _TRADING.search(job["description"]) else "swe"
