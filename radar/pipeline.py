"""One run: fetch, classify, store, publish, notify."""
import os
import shutil
import threading
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from . import classify as c
from . import notify, stats
from .dedupe import merge
from .geo import locate
from .http import FetchError, Http, LaneStopped
from .sources import ADAPTERS, company_id, jsearch, workday
from .storage import open_storage
from .store import CompanyStore, mark_missing, mark_seen
from .util import ROOT, iso, load_config, make_excerpt, now_utc, redact, save_json, secret

DATA = ROOT / "data"
CACHE = ROOT / ".cache" / "descriptions"
SITE_SRC = ROOT / "site"
SITE_OUT = ROOT / "_site"
MIN_FULL_DESCRIPTION = 200

_print_lock = threading.Lock()


def log(message):
    with _print_lock:
        print(redact(message), flush=True)


def text_hash(raw):
    """Changes when anything we classify from changes, so unchanged jobs are not read again."""
    parts = [raw["title"], raw.get("description") or "", raw["url"] or "", *raw["locations"]]
    return f"{zlib.crc32(chr(10).join(parts).encode()):08x}"


def build_record(raw, company_name, source, cid, old, settings, now, default_country=None):
    """A stored job, or None when it is not relevant."""
    description = raw.get("description") or ""
    details = c.classify(raw["title"], description)
    if details is None:
        return None
    place = locate(raw["locations"], raw.get("country_codes") or [])
    if not place["country"] and place["region"] == "Other" and (raw.get("fallback_locations") or default_country):
        fallback = locate(raw.get("fallback_locations") or [])
        place = fallback if fallback["country"] else locate([], [default_country])
    record = {
        "id": f"{cid}:{raw['ext_id']}",
        "source": source,
        "company": company_name,
        "title": raw["title"],
        "url": raw["url"],
        "locations": raw["locations"][:12],
        "posted_at": raw.get("posted_at") or (old or {}).get("posted_at"),
        "first_seen": (old or {}).get("first_seen") or iso(now),
        "desc_complete": raw.get("desc_complete", len(description) >= MIN_FULL_DESCRIPTION),
        "excerpt": make_excerpt(description, settings["excerpt_chars"]),
        "version": c.CLASSIFIER_VERSION,
        "text_hash": text_hash(raw),
        **place,
        **details,
    }
    for key in ("path", "direct_link"):
        if raw.get(key) is not None:
            record[key] = raw[key]
    mark_seen(record, now)
    return record


def update_company(storage, company, http, settings, now, deadline):
    """Fetch one company and update its file. Returns its health entry."""
    cid, source = company_id(company), company["source"]
    raws, complete = ADAPTERS[source].fetch(company, http, settings.get(source))
    store = CompanyStore(storage, cid)
    seen = {r["ext_id"]: r for r in raws}
    waiting = 0
    if source == "workday":
        waiting = _update_workday(storage, company, cid, store, seen, http, settings, now, deadline)
    else:
        for ext_id, raw in seen.items():
            old = store.jobs.get(ext_id)
            if old and old.get("text_hash") == text_hash(raw) and old["version"] == c.CLASSIFIER_VERSION:
                mark_seen(old, now)
                continue
            record = build_record(raw, company["name"], source, cid, old, settings, now, company.get("default_country"))
            if record:
                store.jobs[ext_id] = record
            elif ext_id in store.jobs:
                del store.jobs[ext_id]  # still listed, but the rules no longer consider it relevant
    _handle_missing(company, store, seen, complete, http, settings, now)
    store.save(c.CLASSIFIER_VERSION)
    note = f"{waiting} descriptions still to fetch" if waiting else ""
    return {"status": "ok", "listed": len(raws), "open_jobs": sum(not j.get("closed_at") for j in store.jobs.values()), "note": note}


def _update_workday(storage, company, cid, store, seen, http, settings, now, deadline):
    details = storage.load_descriptions(cid)
    if store.skipped_version != c.CLASSIFIER_VERSION:
        store.skipped = set()
    budget, waiting = settings["workday"]["max_new_descriptions_per_company"], 0
    # Definite hardware titles first, then software, then generic ones.
    order = {"FPGA/RTL": 0, "ASIC/Verification": 1, "Embedded/Firmware": 1, "Other Relevant": 1, "Software": 2, "maybe": 3}
    todo = sorted(((order[t], e, r, t) for e, r in seen.items() if (t := c.track_from_title(r["title"]))), key=lambda x: x[:2])
    for _, ext_id, raw, track in todo:
        old = store.jobs.get(ext_id)
        if ext_id in store.skipped:
            continue
        if old and old["desc_complete"] and old["title"] == raw["title"] and (
                old["version"] == c.CLASSIFIER_VERSION or (ext_id not in details and budget <= 0)):
            mark_seen(old, now)
            old.update(url=raw["url"], path=raw["path"])
            continue
        detail = details.get(ext_id)
        if not detail or detail["title"] != raw["title"]:
            detail = None
            if budget > 0 and time.monotonic() < deadline and not http.stopped(raw["url"]):
                budget -= 1
                try:
                    detail = workday.describe(company, http, raw["path"])
                    detail["title"] = raw["title"]
                    details[ext_id] = detail
                except LaneStopped:
                    pass
                except FetchError as exc:
                    log(f"  {company['name']}: description failed, {exc}")
        if detail:
            full = {**raw, "description": detail["description"], "locations": [x for x in detail["locations"] if x] or raw["locations"],
                    "posted_at": detail["posted_at"]}
            record = build_record(full, company["name"], "workday", cid, old, settings, now)
            if record:
                store.jobs[ext_id] = record
            else:
                store.skipped.add(ext_id)
                store.jobs.pop(ext_id, None)
            continue
        waiting += 1
        if old:
            mark_seen(old, now)
        elif track != "maybe":
            # The title alone is enough to list it. Skills and years follow once the description arrives.
            raw = {**raw, "locations": raw["locations"] + [raw["path"].split("/")[2].replace("-", " ")] if raw["path"].count("/") > 2 else raw["locations"]}
            store.jobs[ext_id] = build_record(raw, company["name"], "workday", cid, None, settings, now)
    keep = set(seen) | set(store.jobs)
    storage.save_descriptions(cid, {k: v for k, v in details.items() if k in keep})
    return waiting


def _handle_missing(company, store, seen, complete, http, settings, now):
    missing = [(j["last_seen"], e) for e, j in store.jobs.items() if e not in seen and not j.get("closed_at")]
    checks = settings["workday"]["max_missing_checks_per_company"]
    for _, ext_id in sorted(missing):
        job = store.jobs[ext_id]
        if not complete:
            # The search was cut off, so ask for the posting itself before calling it missing.
            if checks <= 0 or not job.get("path"):
                continue
            checks -= 1
            try:
                if workday.describe(company, http, job["path"])["open"]:
                    mark_seen(job, now)
                    continue
            except LaneStopped:
                return
            except FetchError as exc:
                if exc.status not in (403, 404, 410):
                    continue
        mark_missing(job, now, settings["close_after_missing_days"])
    if complete:
        store.skipped &= set(seen)
    # Closed jobs stay for the record, but their text is dropped after 30 days.
    cutoff = iso(now - timedelta(days=30))
    for job in store.jobs.values():
        if job.get("closed_at") and job["closed_at"] < cutoff:
            job["excerpt"] = ""


def _run_company(storage, company, http, settings, now, deadline, health):
    cid = company_id(company)
    previous = health.get(cid, {})
    started = time.monotonic()
    try:
        entry = update_company(storage, company, http, settings, now, deadline)
        entry["last_success"] = iso(now)
    except Exception as exc:  # one broken source must not stop the run
        reason = str(exc) if isinstance(exc, FetchError) else f"{type(exc).__name__} while reading the feed"
        entry = {"status": "deferred" if isinstance(exc, LaneStopped) else "failed", "note": redact(reason),
                 "last_success": previous.get("last_success"), "open_jobs": previous.get("open_jobs", 0)}
    entry.update(name=company["name"], source=company["source"], checked_at=iso(now), seconds=round(time.monotonic() - started, 1))
    log(f"{entry['status']:9}{company['name']} ({company['source']}): {entry.get('open_jobs', 0)} open jobs, {entry['seconds']}s {entry['note']}")
    return cid, entry


def fetch_companies(storage, companies, settings, now, health):
    http = Http(settings["http"])
    limit = settings["workday"]
    deadline = time.monotonic() + limit["time_budget_minutes"] * 60
    fast = [x for x in companies if x["source"] != "workday"]
    recent = iso(now - timedelta(hours=limit["hours_between_fetches"]))
    slow = [x for x in companies if x["source"] == "workday" and (health.get(company_id(x), {}).get("last_success") or "") < recent]
    # Longest-waiting first, so a stopped run resumes where it left off.
    slow.sort(key=lambda x: health.get(company_id(x), {}).get("last_success") or "")

    def one(company):
        if company["source"] == "workday" and time.monotonic() > deadline:
            old = health.get(company_id(company), {})
            return company_id(company), {**old, "status": "deferred", "note": "time budget used, next run continues", "name": company["name"], "source": "workday"}
        return _run_company(storage, company, http, settings, now, deadline, health)

    with ThreadPoolExecutor(settings["http"]["parallel_companies"]) as pool, ThreadPoolExecutor(1) as single:
        futures = [pool.submit(one, x) for x in fast] + [single.submit(one, x) for x in slow]
        for future in futures:
            cid, entry = future.result()
            health[cid] = entry


def fetch_jsearch(storage, settings, now, enabled=True):
    key = secret("RAPIDAPI_KEY")
    if not key:
        return {"status": "skipped", "note": "RAPIDAPI_KEY is not set"}
    if not enabled:
        return {"status": "skipped", "note": "turned off for this run"}
    state = storage.load_doc("jsearch_usage")
    try:
        raws, entry = jsearch.fetch(key, settings["jsearch"], state, lambda: storage.save_doc("jsearch_usage", state),
                                    (settings["http"]["timeout_connect"], settings["http"]["timeout_read"]), today=now.date())
        store = CompanyStore(storage, "jsearch")
        for raw in raws:
            old = store.jobs.get(raw["ext_id"])
            record = build_record(raw, raw["company"], "jsearch", "jsearch", old, settings, now)
            if record:
                store.jobs[raw["ext_id"]] = record
        store.save(c.CLASSIFIER_VERSION)
        entry["open_jobs"] = len(store.jobs)
    except Exception as exc:
        entry = {"status": "failed", "note": type(exc).__name__}
    quota = jsearch.Quota(state, settings["jsearch"]["daily_cap"], settings["jsearch"]["monthly_cap"], 0, lambda: None, now.date())
    entry["used_today"], entry["used_31_days"] = quota.used_today(), quota.used_in_window()
    entry["remaining_reported"] = state.get("remaining_reported")
    entry["empty_searches"] = sorted(k for k, v in state.get("last_result_by_search", {}).items() if v["jobs"] == 0)
    log(f"{entry['status']:9}JSearch: {entry['used_today']} requests today, {entry['used_31_days']} in 31 days. {entry.get('note', '')}")
    return entry


def open_jobs(storage, settings, now):
    """All open jobs, deduplicated and scored, best first."""
    jobs = storage.open_jobs()
    stale = (now.date() - timedelta(days=settings["jsearch"]["not_seen_recently_days"])).isoformat()
    merged = merge(jobs)
    for job in merged:
        job["stale"] = job["source"] == "jsearch" and job["last_seen"] < stale
        job["for_me"] = c.is_for_me(job, settings)
        job["points"] = c.score_points(job, settings)
        job["score"] = sum(job["points"].values())
    return sorted(merged, key=lambda j: (-j["score"], j["first_seen"], j["id"]))


_TABLE_FIELDS = ("id", "title", "company", "url", "region", "country", "city", "countries", "track", "level", "level_basis", "min_years", "years_by_degree",
                 "visa", "skills", "sources", "posted_at", "first_seen", "last_seen", "desc_complete", "stale", "for_me", "score", "points")
_DETAIL_FIELDS = ("excerpt", "locations", "visa_evidence", "years_evidence", "contact_email")


def compact(job):
    """Leave out empty fields to keep the page light. Zero is kept: 0 years is not "not stated"."""
    return {k: job[k] for k in _TABLE_FIELDS if job.get(k) is not None and job[k] is not False and job[k] not in ("", [], {})}


def publish(storage, settings, now, jobs=None):
    """Build the static site from site/ and the saved data."""
    jobs = open_jobs(storage, settings, now) if jobs is None else jobs
    if SITE_OUT.exists():
        shutil.rmtree(SITE_OUT)
    shutil.copytree(SITE_SRC, SITE_OUT)
    out = SITE_OUT / "data"
    details = {}
    table = []
    for job in jobs:
        group = job["id"].split(":", 1)[0]
        details.setdefault(group, {})[job["id"]] = {k: job[k] for k in _DETAIL_FIELDS if job.get(k)}
        table.append(compact(job))
    save_json(out / "jobs.json", {"generated_at": iso(now), "score_max": c.score_max(settings), "jobs": table}, compact=True)
    for group, items in details.items():
        save_json(out / "details" / f"{group}.json", items, compact=True)
    save_json(out / "history.json", stats.load_history(storage), compact=True)
    save_json(out / "health.json", storage.load_doc("health"), compact=True)
    insights = storage.load_doc("insights")
    save_json(out / "insights.json", {k: insights.get(k) for k in ("text", "generated_at")}, compact=True)
    return jobs


def run(only=None, use_jsearch=True, use_notify=True, use_gemini=True, use_workday=True):
    settings, now = load_config("settings.json"), now_utc()
    storage = open_storage(DATA, CACHE)
    companies = load_config("companies.json")["companies"]
    if only:
        companies = [x for x in companies if company_id(x) in only]
    if not use_workday:
        companies = [x for x in companies if x["source"] != "workday"]
    state = storage.load_doc("state")
    first_run = not state.get("first_run_at")
    saved = storage.load_doc("health")
    configured = {company_id(x) for x in load_config("companies.json")["companies"]}
    sources = {k: v for k, v in saved.get("sources", {}).items() if k in configured}

    features = saved.get("features", {})
    features["database"] = {"status": "ok", "note": "Postgres"} if storage.name == "Postgres" else {
        "status": "skipped", "note": "DB_SERVICE_URI is not set, using JSON files in the repo"}
    with ThreadPoolExecutor(1) as side:
        jsearch_job = side.submit(fetch_jsearch, storage, settings, now, use_jsearch)
        fetch_companies(storage, companies, settings, now, sources)
        features["jsearch"] = jsearch_job.result()

    jobs = open_jobs(storage, settings, now)
    stats.save_snapshot(storage, [j for j in jobs if not j["stale"]], now.date().isoformat())
    timeout = (settings["http"]["timeout_connect"], 60)

    if use_gemini:
        insights, features["gemini"] = notify.gemini(
            stats.summary_text([j for j in jobs if not j["stale"]]), storage.load_doc("insights"), settings, now, timeout)
        storage.save_doc("insights", insights)
    else:
        features["gemini"] = {"status": "skipped", "note": "turned off for this run"}
    fresh = [j for j in jobs if j["for_me"] and j["first_seen"] == iso(now)]
    features["telegram"] = notify.telegram(fresh, settings, first_run, timeout) if use_notify else {
        "status": "skipped", "note": "turned off for this run"}

    storage.save_doc("health", {"updated_at": iso(now), "sources": sources, "features": features})
    storage.save_doc("state", {"first_run_at": state.get("first_run_at") or iso(now), "last_run_at": iso(now)})
    publish(storage, settings, now, jobs)
    if storage.name == "Postgres" and os.environ.get("GITHUB_ACTIONS"):
        # The data is in the database. This small file gives each scheduled run something to commit, which keeps the schedule
        # alive. Local runs leave it alone, so they never get in the way of git pull.
        save_json(DATA / "last_run.json", {"finished": iso(now), "open_jobs": len(jobs), "for_me": sum(j["for_me"] for j in jobs)})
    storage.close()
    bad = [s["name"] for s in sources.values() if s["status"] != "ok"]
    log(f"Done: {len(jobs)} open jobs, {sum(j['for_me'] for j in jobs)} for you, {len(fresh)} of those new. "
        f"Telegram: {features['telegram']['note']}. Gemini: {features['gemini']['note']}. Not ok: {', '.join(bad) or 'none'}")
