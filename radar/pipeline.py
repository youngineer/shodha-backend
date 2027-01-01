"""One run: fetch, classify, store, publish, notify."""
import hashlib
import json
import os
import re
import shutil
import threading
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from . import classify as c
from . import alerts, boards, curl, enrich, notify, pay, stats, timing, trends, vectors, workmode, worth
from .dedupe import AGGREGATORS, UNKNOWN_EMPLOYER, Listings, merge, merge_closed, norm_company
from .geo import locate
from .http import FetchError, Http, LaneStopped
from .llm import Gemini
from .sources import ADAPTERS, LISTED_IN_STEPS, a16z, api_url, careersgov, company_id, jsearch, platforms
from .startups import belongs, feeds_in, find_feeds
from .storage import JsonStorage, StorageError, open_storage
from .lease import only_run
from .sources.listing import too_few
from .sources.workday import site_url
from .store import CompanyStore, mark_missing, mark_seen
from .tenants import Board, Tenants
from .util import ROOT, iso, load_config, make_excerpt, now_utc, redact, save_json, secret

DATA = ROOT / "data"
CACHE = ROOT / ".cache" / "descriptions"
DRY_RUN = ROOT / ".cache" / "dry-run"
SITE_SRC = ROOT / "site"
SITE_OUT = ROOT / "_site"
MIN_FULL_DESCRIPTION = 200
RUNS_SHOWN = 120
FIRST_LOAD_DAYS = 30  # how long a list that was cut off on its first reading may still bring in old postings
NO_PROOF_OF_EMPTY = ("successfactors",)  # a sitemap that names other pages but no job may have changed its format
REFUSED = (403, 405, 429)  # what a site answers when it is us it does not want
NEW_DAYS = 14  # texts of postings younger than this come before any backlog
SEARCHED = ("google", "jsearch", "tokyodev")  # a job can drop out of these lists while it is still open

_print_lock = threading.Lock()
_quiet = False


def log(message):
    if _quiet:
        return
    with _print_lock:
        print(redact(message), flush=True)


@contextmanager
def quiet():
    """For a caller that shows progress in its own way."""
    global _quiet
    _quiet = True
    try:
        yield
    finally:
        _quiet = False


def parse_time(text):
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def text_hash(raw):
    """Changes when anything we classify from changes, so unchanged jobs are not read again."""
    parts = [raw["title"], raw.get("description") or "", raw["url"] or "", *raw["locations"]]
    if raw.get("work_mode") or (raw.get("salary") or {}).get("salary_raw"):
        parts.append(json.dumps([raw.get("work_mode"), raw.get("salary")], sort_keys=True))
    return f"{zlib.crc32(chr(10).join(parts).encode()):08x}"


def company_facts(company):
    """What kind of employer it is and who invested in it, from the config."""
    kind = company.get("company_type") or ("HFT / Quant" if company.get("group") == "trading" else "Startup / VC-Backed" if company.get("investors") else "Enterprise")
    return {"company_type": kind, "investor_tags": company.get("investors") or [], "batch": company.get("batch"), "about": company.get("about")}


def employers(storage):
    """Every company with its own feed: the config, the checked startups, and the startups found by earlier runs."""
    companies = list(load_config("companies.json")["companies"])
    taken = {company_id(x): x for x in companies}
    names = {norm_company(x["name"]) for x in companies}
    found = [x for x in storage.load_doc("startup_feeds").get("feeds", {}).values() if x.get("slug")]
    startups = load_config("startups.json") or {}
    retired = set(startups.get("retired", []))  # feeds that are gone, although the employer's website still links to them
    for startup in [*startups.get("companies", []), *found]:
        cid = company_id(startup)
        if cid not in retired and cid not in taken and norm_company(startup["name"]) not in names:
            taken[cid] = startup
            names.add(norm_company(startup["name"]))
            companies.append(startup)
    return companies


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
        **workmode.detect(raw.get("work_mode"), raw["locations"], raw["title"], description, place["countries"]),
        **((raw.get("salary") or {}) if (raw.get("salary") or {}).get("salary_raw") else pay.parse(description, place["country"])),
        **{k: raw[k] for k in ("company_type", "investor_tags", "batch", "about") if raw.get(k)},
    }
    ai = (old or {}).get("ai")
    if ai and ai["key"] == enrich.text_key(raw["title"], description):
        record["ai"] = ai
        enrich.apply(record)
    for key in ("path", "direct_link", "list_title", "board_company", "company_url", "req_id"):
        if raw.get(key) is not None:
            record[key] = raw[key]
    if (old or {}).get("first_load"):
        record["first_load"] = old["first_load"]
    mark_seen(record, now)
    return record


def queue_text(texts, record, title, description):
    """Keep the full text of a job the model has not read yet. Only excerpts are stored, so this is the moment to read it."""
    if texts is not None and record and len(description or "") >= MIN_FULL_DESCRIPTION and (record.get("ai") or {}).get("key") != enrich.text_key(title, description):
        texts[record["id"]] = description


def _doubt(company, listed, reported, was, open_now, settings, now, empty_since=None):
    """Why a list that arrived without an error should still not be taken at its word, or an empty text.

    empty_since: since when every check has returned a valid empty list, see update_company.
    """
    if too_few(listed, reported):
        return f"the site says {reported} jobs but listed {listed}"
    before, rules = was.get("listed") or 0, settings["staleness"]
    days = rules["believe_drop_after_days"]
    waited = was.get("drop_since") and was["drop_since"] < iso(now - timedelta(days=days))
    if not waited and empty_since and max(before, open_now) < rules["small_board_below"]:
        days = rules["believe_empty_small_board_after_days"]
        waited = empty_since <= iso(now - timedelta(days=days))
    if (listed == 0 and open_now or before >= 10 and listed < before * 0.3) and not waited:
        return f"only {listed} jobs listed after {max(before, open_now)} before. The old ones are kept until this has lasted {days} days"
    if listed == 0 and not before and not was.get("drop_since") and not company.get("investors"):
        return "the board is empty and never had a job, so its address may be out of date"
    return ""


def _mark_first_load(store, before, waiting, cut_off, now):
    """Mark the postings a new source already had when we first read it, so they do not all become alerts. See alerts.quiet.

    Postings whose text comes in a later run belong to them. So do dated ones that a cut-off list brings in later.
    """
    load = store.first_load
    if store.never_read:
        load = {"at": iso(now), "waiting": [], "cut_off": cut_off}
    elif not load:
        return
    late = set(load["waiting"])
    more = load["cut_off"] and load["at"] > iso(now - timedelta(days=FIRST_LOAD_DAYS))
    for ext_id in store.jobs.keys() - before:
        if store.never_read or ext_id in late or more and store.jobs[ext_id].get("posted_at"):
            store.jobs[ext_id]["first_load"] = load["at"]
    load["waiting"] = sorted(waiting if store.never_read else late & set(waiting))
    load["cut_off"] = load["cut_off"] and cut_off
    store.first_load = load if load["waiting"] or load["cut_off"] else {}


def update_company(storage, company, http, settings, now, deadline, texts=None, was=None, sweeps=None, adapter=None):
    """Fetch one company and update its file. Returns its health entry. `was` is the entry of the check before.

    `sweeps` counts down how many full readings each platform may still start in this run, so they do not all come due together.
    `adapter` stands in for the platform's own, to record its answers or to play them back, see shards.py.
    """
    cid, source = company_id(company), company["source"]
    adapter = adapter or ADAPTERS[source]
    store = CompanyStore(storage, cid)
    before = set(store.jobs)
    if source in LISTED_IN_STEPS:
        config = settings[source]
        board = Board(storage, cid, config["full_sweep_hours"], config.get("full_sweep_hours_capped", 0), clock=lambda: now, out_of_time=lambda: time.monotonic() > deadline)
        if board.full_due and not board.progress and source in (sweeps or {}):
            board.full_due = not board.full_at or sweeps[source] > 0
            sweeps[source] -= board.full_due
        if store.skipped_version not in (None, c.CLASSIFIER_VERSION):
            board.full_due = True  # the rules changed, so every title is judged again
        listing = adapter.fetch(company, http, config, board)
    else:
        listing = adapter.fetch(company, http, settings.get(source))
    raws, complete = listing
    recent_only = getattr(listing, "recent_only", False)
    was, partial = was or {}, getattr(listing, "partial", False)
    # Any other outcome, also an error, leaves this out of the entry, so the wait starts again.
    empty_since = (was.get("empty_since") or iso(now)) if not raws and complete and source not in NO_PROOF_OF_EMPTY and not recent_only and not partial and not getattr(listing, "reported", None) else None
    doubt = "" if recent_only or partial else _doubt(company, len(raws), getattr(listing, "reported", None), was, sum(not j.get("closed_at") for j in store.jobs.values()), settings, now, empty_since)
    seen = {r["ext_id"]: r for r in raws}
    waiting = []
    listed_only = {k: r for k, r in seen.items() if not r["description"] and not r.get("irrelevant")} if hasattr(adapter, "describe") else {}
    if listed_only:
        waiting = _update_from_list(storage, company, cid, store, listed_only, http, settings, now, deadline, texts, recent_only, adapter)
    for ext_id, raw in seen.items():
        if raw.get("irrelevant"):  # judged by its text when it was read, and recorded without it
            store.jobs.pop(ext_id, None)
        elif ext_id not in listed_only:
            old = store.jobs.get(ext_id)
            if old and old.get("text_hash") == text_hash(raw) and old["version"] == c.CLASSIFIER_VERSION:
                mark_seen(old, now)
                queue_text(texts, old, raw["title"], raw["description"])
                continue
            record = build_record(raw, raw.get("company") or company["name"], source, cid, old, settings, now, company.get("default_country"))
            queue_text(texts, record, raw["title"], raw["description"])
            if record:
                store.jobs[ext_id] = record
            elif ext_id in store.jobs:
                del store.jobs[ext_id]  # still listed, but the rules no longer consider it relevant
    if not recent_only and not doubt:
        _handle_missing(company, store, seen, complete, http, settings, now, adapter)
    facts = company_facts(company)
    for job in store.jobs.values():
        if not job.get("closed_at") and source not in AGGREGATORS:
            job.update(facts)
    _mark_first_load(store, before, waiting, bool(partial or doubt or not complete and not recent_only), now)
    store.save(c.CLASSIFIER_VERSION)
    if getattr(listing, "done", None):
        listing.done(waiting)
    note = ". ".join(p.rstrip(".") for p in (doubt, getattr(listing, "note", ""), f"{len(waiting)} descriptions still to fetch" if waiting else "") if p)
    entry = {"status": "partial" if partial or doubt else "ok", "listed": was.get("listed") if recent_only or partial or doubt else len(raws),
             "reported": getattr(listing, "reported", None) or (was.get("reported") if recent_only else None),
             "open_jobs": sum(not j.get("closed_at") for j in store.jobs.values()), "new_jobs": len(store.jobs.keys() - before), "note": note}
    if doubt or not raws and was.get("drop_since"):  # a drop that is believed stays believed while the list is empty
        entry["drop_since"] = was.get("drop_since") or iso(now)
    if empty_since:
        entry["empty_since"] = empty_since
    return entry


def _update_from_list(storage, company, cid, store, seen, http, settings, now, deadline, texts=None, recent_only=False, adapter=None):
    """For feeds that list jobs without their text: ask for the text of relevant titles, a limited number per run.

    Returns the ids that still wait for their text.
    """
    source = company["source"]
    adapter = adapter or ADAPTERS[source]
    details = storage.load_descriptions(cid)
    if store.skipped_version != c.CLASSIFIER_VERSION:
        store.skipped = set()
    limits, waiting = settings.get(source, {}), []
    budget = limits.get("max_new_descriptions_per_company", settings["max_new_descriptions_per_company"])
    if company.get("feed") == "sitemap":
        budget = limits.get("max_new_descriptions_per_sitemap", budget)
    # Recent postings before the backlog. In each part hardware titles, then software, then generic ones, from the newest.
    fresh = iso(now - timedelta(days=NEW_DAYS))[:10]
    refusals, limit = 0, settings["http"]["refusals_before_stopping"]
    order = {"FPGA/RTL": 0, "ASIC/Verification": 1, "Embedded/Firmware": 1, "Other Relevant": 1, "Software": 2, "maybe": 3}
    todo = [(order[t], e, r, t) for e, r in sorted(seen.items()) if (t := c.track_from_title(r["title"]))]
    age = lambda raw: raw.get("posted_at") or raw.get("changed_at") or ""  # noqa: E731
    todo.sort(key=lambda x: age(x[2]), reverse=True)
    todo.sort(key=lambda x: (age(x[2]) < fresh, x[0]))
    for _, ext_id, raw, track in todo:
        old = store.jobs.get(ext_id)
        if ext_id in store.skipped:
            continue
        if old and old["desc_complete"] and (old.get("list_title") or old["title"]) == raw["title"] and (
                old["version"] == c.CLASSIFIER_VERSION or (ext_id not in details and budget <= 0)):
            mark_seen(old, now)
            old.update(url=raw["url"], path=raw["path"])
            if ext_id in details:
                queue_text(texts, old, old["title"], details[ext_id]["description"])
            continue
        detail, stored = details.get(ext_id), ext_id in details
        if not detail or detail["title"] != raw["title"]:
            detail = None
            if budget > 0 and time.monotonic() < deadline and not http.stopped(raw["url"]):
                budget -= 1
                try:
                    detail = adapter.describe(company, http, raw["path"])
                    detail["title"] = raw["title"]
                    details[ext_id] = detail
                    refusals = 0
                except LaneStopped as exc:
                    budget = 0
                    log(f"  {company['name']}: no more descriptions in this run, {exc}")
                except FetchError as exc:
                    log(f"  {company['name']}: description failed, {exc}")
                    refusals = refusals + 1 if exc.status in REFUSED else 0
                    if refusals >= limit:
                        budget = 0
                        log(f"  {company['name']}: {refusals} refusals in a row, no more descriptions in this run")
        if detail:
            full = {**raw, "description": detail["description"], "locations": [x for x in detail["locations"] if x] or raw["locations"],
                    "posted_at": detail["posted_at"] or raw["posted_at"], "country_codes": detail.get("country_codes") or raw["country_codes"], "url": detail.get("url") or raw["url"],
                    "work_mode": detail.get("work_mode") or raw.get("work_mode")}
            if detail.get("display_title"):
                full.update(title=detail["display_title"], list_title=raw["title"])
            record = build_record(full, company["name"], source, cid, old, settings, now, company.get("default_country"))
            queue_text(texts, record, full["title"], full["description"])
            if record:
                store.jobs[ext_id] = record
            else:
                store.skipped.add(ext_id)
                store.jobs.pop(ext_id, None)
                if not stored:
                    del details[ext_id]  # the text of an irrelevant posting is never saved
            continue
        waiting.append(ext_id)
        if old:
            mark_seen(old, now)
        elif track != "maybe" and not raw.get("title_from_url"):
            # The title alone is enough to list it. Skills and years follow once the description arrives.
            if source == "workday" and raw["path"].count("/") > 2:
                raw = {**raw, "locations": raw["locations"] + [raw["path"].split("/")[2].replace("-", " ")]}
            store.jobs[ext_id] = build_record(raw, company["name"], source, cid, None, settings, now, company.get("default_country"))
    if recent_only:  # jobs that a short check does not list may still wait for the model
        for ext_id, detail in details.items():
            if ext_id not in seen and (old := store.jobs.get(ext_id)) and not old.get("closed_at"):
                queue_text(texts, old, old["title"], detail["description"])
    keep = set(seen) | set(store.jobs)
    storage.save_descriptions(cid, {k: v for k, v in details.items() if k in keep})
    return waiting


def _handle_missing(company, store, seen, complete, http, settings, now, adapter=None):
    adapter = adapter or ADAPTERS[company["source"]]
    missing = [(j["last_seen"], e) for e, j in store.jobs.items() if e not in seen and not j.get("closed_at")]
    checks = settings.get(company["source"], {}).get("max_missing_checks_per_company", settings["max_missing_checks_per_company"]) if hasattr(adapter, "describe") else 0
    refusals = 0
    for _, ext_id in sorted(missing):
        job = store.jobs[ext_id]
        if not complete:
            # The search was cut off, so ask for the posting itself before calling it missing.
            if checks <= 0 or not job.get("path"):
                continue
            checks -= 1
            try:
                if adapter.describe(company, http, job["path"])["open"]:
                    mark_seen(job, now)
                    continue
            except LaneStopped:
                return
            except FetchError as exc:
                if exc.status not in (404, 410):  # 403 can also mean that we are not welcome
                    refusals = refusals + 1 if exc.status in REFUSED else 0
                    if refusals >= settings["http"]["refusals_before_stopping"]:
                        return
                    continue
        mark_missing(job, now, settings["close_after_missing_days"])
    if complete:
        store.skipped &= set(seen)
    # Closed jobs stay for the record, but their text is dropped after 30 days.
    cutoff = iso(now - timedelta(days=30))
    for job in store.jobs.values():
        if job.get("closed_at") and job["closed_at"] < cutoff:
            job["excerpt"] = ""


def _known(entry):
    """The number of open jobs, in words that never pass off an unchecked source as an empty one."""
    if entry.get("open_jobs") is None:
        return "not checked yet"
    return f"{entry['open_jobs']} open jobs" + ("" if entry["status"] == "ok" else f" known, last complete check {entry.get('last_success') or 'never'}")


def _run_company(storage, company, http, settings, now, deadline, health, texts=None, sweeps=None, adapter=None):
    cid = company_id(company)
    previous = health.get(cid, {})
    started = time.monotonic()
    try:
        entry = update_company(storage, company, http, settings, now, deadline, texts, previous, sweeps, adapter)
        entry["last_success"] = iso(now) if entry["status"] == "ok" else previous.get("last_success")
    except Exception as exc:  # one broken source must not stop the run
        reason = str(exc) if isinstance(exc, FetchError) else f"{type(exc).__name__} while reading the feed"
        entry = {"status": "deferred" if isinstance(exc, LaneStopped) else "failed", "note": redact(reason),
                 "last_success": previous.get("last_success"), "listed": previous.get("listed"), "reported": previous.get("reported"),
                 "open_jobs": previous.get("open_jobs") if previous.get("last_success") or previous.get("open_jobs") else None,
                 **({"drop_since": previous["drop_since"]} if previous.get("drop_since") else {})}
        if refused := previous.get("refused_since") or (iso(now) if getattr(exc, "status", None) in REFUSED else None):
            entry["refused_since"] = refused  # until the site answers again, whatever goes wrong in between
    entry["tried_at"], entry["tracked_since"] = iso(now), previous.get("tracked_since") or iso(now)
    # A postponed company keeps its old date, so it stays at the front of the queue.
    checked = previous.get("checked_at") if entry["status"] == "deferred" else iso(now)
    entry.update(name=company["name"], source=company["source"], checked_at=checked, seconds=round(time.monotonic() - started, 1))
    log(f"{entry['status']:9}{company['name']} ({company['source']}): {_known(entry)}, {entry['seconds']}s {entry['note']}")
    return cid, entry


def resting(company, settings, now, health):
    """When a site that refuses us is asked again, or None when it may be asked now. Only for sources with `daily_while_refused`."""
    entry = health.get(company_id(company), {})
    if not entry.get("refused_since") or not settings.get(company["source"], {}).get("daily_while_refused"):
        return None
    until = iso(parse_time(entry["tried_at"]) + timedelta(hours=settings["schedule"]["min_hours_daily"]))
    return until if until > iso(now) else None


def due_companies(companies, settings, now, health):
    """The companies to fetch now, longest-waiting first within each part.

    FPGA, chip, trading and Singapore employers are due on every scheduled run. The rest take turns: each run takes the
    quarter that has waited longest, so all of them are read once a day however the runs are spaced.
    """
    plan = settings["schedule"]

    def checked(company):
        return health.get(company_id(company), {}).get("checked_at") or ""

    def waiting(items, hours):
        limit = iso(now - timedelta(hours=hours))
        return sorted((x for x in items if checked(x) < limit), key=checked)

    often = [x for x in companies if x.get("group") in plan["every_run_groups"]]
    daily = [x for x in companies if x.get("group") not in plan["every_run_groups"]]
    size = max(-(-len(daily) // plan["runs_per_day"]), plan["smallest_batch"])
    return waiting(often, plan["min_hours_every_run"]) + waiting(daily, plan["min_hours_daily"])[:size]


def workday_due(companies, settings, now, health, tenants, everything=False, ignore_cooldown=False):
    """Workday employers to ask now, the one without a successful check for the longest time first.

    Among equals the one that was tried longest ago leads, so the same employer never leads twice. Employers that asked us to
    wait are left out until their time is up, also with `everything`, unless `ignore_cooldown` is set. Returns (due, waiting), where waiting is {company id: when it may be asked}.
    """
    plan, due, waiting = settings["schedule"], [], {}
    for company in companies:
        cid = company_id(company)
        entry = health.get(cid, {})
        hours = plan["min_hours_every_run" if company.get("group") in plan["every_run_groups"] else "min_hours_daily"]
        if not ignore_cooldown and (until := tenants.next_try(urlsplit(site_url(company)).hostname)):
            waiting[cid] = until
        elif everything or (entry.get("last_success") or "") < iso(now - timedelta(hours=hours)):
            due.append((entry.get("last_success") or "", entry.get("tried_at") or "", company))
    return [company for *_, company in sorted(due, key=lambda x: x[:2])], waiting


def remember(tenants, http, company, entry):
    """Keep what this visit taught us about the employer's host."""
    host = urlsplit(api_url(company)).hostname
    if entry["status"] == "ok" and not http.stopped(api_url(company)):
        tenants.answered(host)
    # Other lanes add to this table at the same time, so only this host's entry is taken.
    tenants.keep_robots({host: http.robots_text[host]} if host in http.robots_text else {})


def fetch_companies(storage, companies, settings, now, health, side_jobs=(), texts=None, tenants=None, after=lambda: None, read=None, grace=None):
    """Read the given companies. Each worker handles one host at a time, so requests to a host never overlap.

    `after` is called when an employer read in steps is done, to save the progress of a slow run. `read` replaces _run_company.
    With `grace`, no request at all is sent once that many seconds have passed after the time budget, so the end is certain.
    """
    deadline = time.monotonic() + settings["http"]["time_budget_minutes"] * 60
    http = Http(settings["http"], halted=lambda: grace is not None and time.monotonic() > deadline + grace, obey_robots=True, on_challenge=tenants.challenged if tenants else None, robots=tenants.robots() if tenants else None,
                platforms=platforms(companies))
    if any(x["source"] == "workday" for x in companies) and curl.problem():
        log(curl.problem())
    sweeps = {x: settings[x]["full_sweeps_per_run"] for x in LISTED_IN_STEPS if "full_sweeps_per_run" in settings.get(x, {})}
    lanes = {}
    for company in companies:
        lanes.setdefault(http.lane(api_url(company)), []).append(company)

    def read_lane(members):
        done = []
        for company in members:
            if time.monotonic() > deadline:
                cid = company_id(company)
                done.append((cid, {**health.get(cid, {}), "status": "deferred", "note": "time budget used, next run continues",
                                   "name": company["name"], "source": company["source"]}))
            else:
                done.append((read or _run_company)(storage, company, http, settings, now, deadline, health, texts, sweeps))
                http.rest(api_url(company))
                if tenants and company["source"] in LISTED_IN_STEPS:
                    remember(tenants, http, company, done[-1][1])
                    health.update([done[-1]])
                    after()
        return done

    with closing(http), ThreadPoolExecutor(settings["http"]["parallel_hosts"]) as pool:
        side = [pool.submit(job) for job in side_jobs]
        # The longest queues start first, so one slow host does not hold up the end of the run.
        futures = [pool.submit(read_lane, members) for members in sorted(lanes.values(), key=len, reverse=True)]
        for future in futures:
            health.update(future.result())
        return [job.result() for job in side]


def fetch_jsearch(storage, settings, now, enabled=True, texts=None):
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
            if raw["desc_complete"]:
                queue_text(texts, record, raw["title"], raw["description"])
            if record:
                store.jobs[raw["ext_id"]] = record
        store.save(c.CLASSIFIER_VERSION)
        entry["open_jobs"] = sum(not j.get("closed_at") for j in store.jobs.values())
    except StorageError:  # not JSearch's fault, and nothing else could be saved either
        raise
    except Exception as exc:
        entry = {"status": "failed", "note": type(exc).__name__}
    quota = jsearch.Quota(state, settings["jsearch"]["daily_cap"], settings["jsearch"]["monthly_cap"], 0, lambda: None, now.date())
    entry["used_today"], entry["used_31_days"] = quota.used_today(), quota.used_in_window()
    entry["remaining_reported"] = state.get("remaining_reported")
    entry["empty_searches"] = sorted(k for k, v in state.get("last_result_by_search", {}).items() if v["jobs"] == 0)
    log(f"{entry['status']:9}JSearch: {entry['used_today']} requests today, {entry['used_31_days']} in 31 days. {entry.get('note', '')}")
    return entry


def close_unseen(storage, settings, last_success):
    """Close JSearch jobs that no search has returned for a while. A search never lists every job, so one miss means nothing.

    Counted up to the last search that worked, so an outage closes nothing.
    """
    if not last_success:
        return 0
    now = parse_time(last_success)
    store = CompanyStore(storage, "jsearch")
    limit = (now.date() - timedelta(days=settings["jsearch"]["close_after_unseen_days"])).isoformat()
    unseen = [j for j in store.jobs.values() if not j.get("closed_at") and j["last_seen"] < limit]
    for job in unseen:
        job["closed_at"] = iso(now)
    if unseen:
        store.save(store.skipped_version)
    return len(unseen)


def fetch_boards(storage, settings, now, companies, enabled=True, before=(), read_a16z=a16z.fetch):
    """Read the VC boards that allow it. One failing board changes nothing for the others. Returns their health entries."""
    names = {norm_company(x["name"]) for x in companies} | {re.sub(r"[^a-z0-9]", "", x["name"].lower()) for x in companies}
    known = lambda name: norm_company(name.replace("-", " ")) in names or re.sub(r"[^a-z0-9]", "", name.lower()) in names  # noqa: E731
    turns, entries = storage.load_doc("boards"), []
    checked = {b["name"]: b.get("last_success") for b in before}
    for board in load_config("vc_boards.json")["boards"]:
        entry = {"name": board["investor"], "url": board["page"], "status": "skipped", "note": board["blocked"], "last_success": checked.get(board["investor"])}
        entries.append(entry)
        if board["blocked"]:
            continue
        if not enabled:
            entry["note"] = "turned off for this run"
            continue
        try:
            if board["kind"] == "yc":
                entry["note"] = boards.find_new_startups(board, storage, settings, now, {norm_company(x["name"]) for x in companies})
            elif board["kind"] == "a16z":
                raws, read, turn, entry["note"] = read_a16z(board, Http(settings["http"], obey_robots=True), settings["startups"], known, turns.get("a16z", 0))
                entry["open_jobs"] = _save_board(storage, "a16z", board["investor"], raws, read, settings, now, entry["last_success"])
                storage.save_doc("boards", {**turns, "a16z": turn})
            else:
                raise FetchError(f"no reader for boards of kind {board['kind']}")
            entry.update(status="ok", last_success=iso(now))
        except Exception as exc:  # one broken board must not stop the run
            entry.update(status="failed", note=redact(str(exc) if isinstance(exc, FetchError) else f"{type(exc).__name__} while reading the board"))
        log(f"{entry['status']:9}{board['investor']} board: {entry['note']}")
    if enabled:
        try:
            looked, found = discover_employers(storage, settings, now, known)
            log(f"Looked up {looked} employers met on job boards, {found} have a feed of their own.")
        except Exception as exc:  # it is an extra, the next run tries again
            log(f"Employers met on job boards were not looked up ({type(exc).__name__}).")
    return entries


def retire(storage, now, configured):
    """Close the listings named in config/retired_listings.json, whose feed is no longer read. They are kept, and marked, so nothing counts them as closed jobs.

    A listing that is taken out of the file, or whose feed is read again, is opened again. Returns how many changed.
    """
    changed = 0
    for cid, feed in load_config("retired_listings.json").get("feeds", {}).items():
        names = {} if cid in configured else feed["listings"]
        saved, before = storage.load_company(cid), changed
        for ext_id, job in saved.get("jobs", {}).items():
            if ext_id in names and not job.get("closed_at"):
                job["closed_at"], job["retired"] = iso(now), True
            elif ext_id not in names and job.pop("retired", None):
                job["closed_at"] = None
            else:
                continue
            changed += 1
        if changed > before:
            storage.save_company(cid, saved)
    if changed:
        log(f"{changed} listings of feeds that are no longer read were closed or opened again")
    return changed


def close_by_date(storage, settings, now):
    """Close the jobs whose closing date has passed, for sources with `close_after_closing_date`. The date alone decides, so it works while the site is down."""
    if not settings.get("careersgov", {}).get("close_after_closing_date"):
        return 0
    store = CompanyStore(storage, "careersgov-careersgov")
    over = [j for j in store.jobs.values() if not j.get("closed_at") and careersgov.closed_by_date(j, now)]
    for job in over:  # a job the site still lists keeps the time at which it was first closed
        job["closed_at"] = job["date_passed_at"] = job.get("date_passed_at") or iso(now)
    if over:
        store.save(store.skipped_version)
        log(f"Careers@Gov: {len(over)} jobs are past their closing date")
    return len(over)


def discover_employers(storage, settings, now, known):
    """Look for the own job feeds of employers met on boards. Returns how many were found. Every answer is remembered for 60 days."""
    feeds = storage.load_doc("startup_feeds").get("feeds", {})
    again, picked = iso(now - timedelta(days=60)), {}
    for job in storage.open_jobs():
        host = (urlsplit(job.get("company_url") or "").hostname or "").removeprefix("www.")
        if not host or job["company"] == UNKNOWN_EMPLOYER or known(job["company"]):
            continue
        linked = [f for f in feeds_in(f"{job['url']} {job['company_url']}") if belongs(f[1], job["company"], "")]
        key = norm_company(job["company"]) if feeds_in(job["company_url"]) else host
        if feeds.get(key, {}).get("checked", "") < again:
            picked.setdefault(key, {"name": job["company"], "website": job["company_url"], "feed": {"source": linked[0][0], "slug": linked[0][1]} if linked else None})
    picked = dict(list(picked.items())[:settings["startups"]["new_board_employers_per_run"]])
    unknown = [x for x in picked.values() if not x["feed"]]
    for company, feed in zip(unknown, find_feeds(unknown, settings)):
        company["feed"] = feed
    if picked:
        found = {k: {"checked": iso(now), **({"name": x["name"], **x["feed"]} if x["feed"] else {})} for k, x in picked.items()}
        storage.save_doc("startup_feeds", {**storage.load_doc("startup_feeds"), "feeds": {**feeds, **found}})
    return len(picked), sum(bool(x["feed"]) for x in picked.values())


def _save_board(storage, cid, investor, raws, read, settings, now, last_success=None):
    """Save jobs from a board that lists many companies. A job is gone when its company was read in full without it.

    A job whose company is no longer on the board expires after some time, but not right after an outage.
    """
    steady = (last_success or "") > iso(now - timedelta(days=2))
    store = CompanyStore(storage, cid)
    seen = set()
    for raw in raws:
        seen.add(raw["ext_id"])
        raw = {**raw, "investor_tags": [investor]}
        old = store.jobs.get(raw["ext_id"])
        if old and old.get("text_hash") == text_hash(raw) and old["version"] == c.CLASSIFIER_VERSION:
            mark_seen(old, now)
        elif record := build_record(raw, raw["company"], cid, cid, old, settings, now):
            store.jobs[raw["ext_id"]] = record
        else:
            store.jobs.pop(raw["ext_id"], None)
    unseen = (now.date() - timedelta(days=settings["startups"]["board_job_expires_days"])).isoformat()
    for ext_id, job in store.jobs.items():
        if ext_id not in seen and not job.get("closed_at"):
            if job.get("board_company") in read:
                mark_missing(job, now, settings["close_after_missing_days"])
            elif steady and job["last_seen"] < unseen:
                job["closed_at"] = iso(now)
    store.save(c.CLASSIFIER_VERSION)
    return sum(not j.get("closed_at") for j in store.jobs.values())


def read_with_model(storage, gemini, jobs, texts, settings, now):
    """Let the small model read new postings and save what it found with the jobs. Returns (health entry, whether any job was saved)."""
    if not gemini.key:
        return {"status": "skipped", "note": "GEMINI_API_KEY is not set"}, False
    outcome = {}
    readings, note = enrich.run([(j, texts[j["id"]]) for j in jobs if j["id"] in texts], gemini, settings, now, log, outcome)
    by_company = {}
    for job_id, reading in readings.items():
        by_company.setdefault(job_id.split(":", 1)[0], {})[job_id] = reading
    for cid, items in by_company.items():
        store = CompanyStore(storage, cid)
        for job in store.jobs.values():
            if job["id"] in items:
                job["ai"] = items[job["id"]]
                enrich.apply(job)
        store.save(c.CLASSIFIER_VERSION)
    return {"status": "failed" if outcome.get("failed") else "ok", "note": note, "read": len(readings), "queued": sum(j["id"] in texts for j in jobs), **({"out_of_quota": True} if outcome.get("out_of_quota") else {})}, bool(readings)


def keep_unread(storage, jobs, texts):
    """Keep the texts the model had no allowance left for. Only searches need this: other feeds list a job, with its text, until it closes."""
    waiting = {j["id"]: texts[j["id"]] for j in jobs if j["id"] in texts and j["source"] in SEARCHED
               and (j.get("ai") or {}).get("key") != enrich.text_key(j["title"], texts[j["id"]])}
    if waiting or storage.load_doc("unread"):
        storage.save_doc("unread", {"texts": waiting})


def open_jobs(storage, settings, now):
    """All open jobs, deduplicated and scored, best first and the newest first among equals.

    Jobs of employers no longer in the config are left out, and so are copies on job boards of postings the employer has closed.
    """
    companies = employers(storage)
    configured = {company_id(x) for x in companies} | set(AGGREGATORS)
    facts = {norm_company(x["name"]): company_facts(x) for x in companies}
    trends_ids = {company_id(x) for x in companies if x.get("trends_only")}
    trends_names = {norm_company(x["name"]) for x in companies if x.get("trends_only")}
    jobs = [j for j in storage.open_jobs() if j["id"].split(":", 1)[0] in configured and not c.is_excluded(j["title"])]
    gone = Listings(j for j in storage.closed_jobs(iso(now - timedelta(days=60))) if j["source"] not in AGGREGATORS)
    merged = [j for j in merge(jobs) if j["source"] not in AGGREGATORS or not gone.linked(j)]
    oldest = iso(now - timedelta(days=settings["for_me"]["max_age_days"]))
    quiet = alerts.flag_stale(storage.load_doc("health").get("sources", {}), settings, now)
    for job in merged:
        if not job.get("company_type"):  # JSearch does not know the employer, but we may
            job.update(facts.get(norm_company(job["company"]), {}))
        job["opened_at"] = trends.opened_at(job)
        job["old"] = job["opened_at"] < oldest
        feeds = [quiet.get(x.split(":", 1)[0]) for x in (job["id"], *job.get("also", []))]
        if all(feeds):  # still shown, but none of the feeds that list it could be checked lately
            job["stale_since"] = max(entry.get("last_success") or job["last_seen"] for entry in feeds)
        job["unlisted"] = bool(job.get("missing_days"))  # not in the latest list, but not yet missing long enough to be closed
        # Read from the config on every run, so the flag also applies to jobs already saved and to JSearch copies.
        job["trends_only"] = job["id"].split(":", 1)[0] in trends_ids or job["source"] == "jsearch" and norm_company(job["company"]) in trends_names
        job["for_me"] = not (job["trends_only"] or job["old"] or job["unlisted"]) and c.is_for_me(job, settings)
        job["points"] = c.score_points(job, settings)
        job["score"] = sum(job["points"].values())
        worth.add(job)  # shown and sorted by, but never part of the score
    newest = sorted(sorted(merged, key=lambda j: j["id"]), key=lambda j: j["opened_at"], reverse=True)
    return sorted(newest, key=lambda j: -j["score"])


def closed_jobs(storage, jobs, now):
    """Closed jobs for Market trends, each posting once. `jobs` is the result of open_jobs."""
    return merge_closed(storage.closed_jobs(iso(now - timedelta(days=2 * trends.WINDOWS["yearly"]))), jobs)


_TABLE_FIELDS = ("id", "title", "company", "url", "region", "country", "city", "countries", "track", "level", "level_basis", "min_years",
                 "visa", "relocation", "skills", "sources", "posted_at", "first_seen", "opened_at", "desc_complete", "old", "unlisted", "stale_since", "trends_only", "for_me", "score",
                 "work_mode", "remote_scope", *pay.KEYS, "company_type", "investor_tags", "batch", *worth.TABLE_KEYS)
_DETAIL_FIELDS = ("excerpt", "locations", "visa_evidence", "years_evidence", "contact_email", "relocation_evidence", "summary", "fit_reason", "contact_name", "more_skills", "about",
                  "work_mode_basis", "points", "fit", "years_by_degree", *worth.DETAIL_KEYS)


CHUNK_BYTES = 4_500_000  # keep every static chunk well under 5 MiB (and far below Cloudflare's 25 MiB cap)


def compact(job):
    """Leave out empty fields to keep the page light. Zero is kept: 0 years is not "not stated"."""
    return {k: job[k] for k in _TABLE_FIELDS if job.get(k) is not None and job[k] is not False and job[k] not in ("", [], {})}


def _pack_chunks(rows, limit):
    """Split rows into UTF-8 byte-bounded chunks without dropping any row."""
    chunks, current, size = [], [], 0
    for row in rows:
        row_bytes = len(json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode()) + 1
        if current and size + row_bytes > limit:
            chunks.append(current)
            current, size = [], 0
        current.append(row)
        size += row_bytes
    if current:
        chunks.append(current)
    return chunks


def chunk_jobs(rows, limit=CHUNK_BYTES):
    """Priority-pack `for_me` jobs into the first chunk(s), then the remaining jobs in score order.

    Returns [(is_for_me, [row, ...]), ...]. Never drops a job.
    """
    priority = [r for r in rows if r.get("for_me")]
    rest = [r for r in rows if not r.get("for_me")]
    packed = [(True, chunk) for chunk in _pack_chunks(priority, limit)]
    packed.extend((False, chunk) for chunk in _pack_chunks(rest, limit))
    return packed or [(True, [])]


def publish_applications(storage, out, now):
    """Write the applications for the page. They are personal, so they go into _site only, which is served behind the sign-in.

    A problem here never stops the site. The page then says "unavailable", which is not the same as "no applications".
    Returns False after a problem.
    """
    status, table, worked = "unavailable", [], True
    try:
        rows = storage.applications()
        if rows is not None:
            for row in rows:
                text = row["job_description"] or ""
                item = {**{k: row[k] for k in ("id", "company", "role_title", "job_url")}, "applied_at": iso(row["applied_at"].astimezone(timezone.utc)),
                        "shodha_job_id": row["shodha_job_id"], "has_description": bool(text.strip())}
                if re.fullmatch(r"[0-9a-f]{64}", row["pdf_sha256"] or ""):
                    item["pdf_sha256"] = row["pdf_sha256"]
                if item["has_description"]:
                    save_json(out / "applications" / f"{row['id']}.json", {"description": text}, compact=True)
                table.append(item)
            status = "ok"
    except Exception as exc:
        # Only the type: the message can hold application data or the database address.
        log(f"Applications are unavailable ({type(exc).__name__}).")
        table, worked = [], False
        shutil.rmtree(out / "applications", ignore_errors=True)
    save_json(out / "applications.json", {"status": status, "generated_at": iso(now), "applications": table}, compact=True)
    return worked


def publish(storage, settings, now, jobs=None, failed=None, closed=None):
    """Build the static site from site/ and the saved data. Only reads the storage. Adds to the list `failed` what could not be shown.

    `closed` is the result of closed_jobs for the same `jobs`.
    """
    jobs = open_jobs(storage, settings, now) if jobs is None else jobs
    closed = closed_jobs(storage, jobs, now) if closed is None else closed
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
    manifest_chunks = []
    for index, (is_for_me, chunk_rows) in enumerate(chunk_jobs(table)):
        filename = f"jobs-{index}.json"
        payload = {"jobs": chunk_rows}
        encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
        chunk_hash = hashlib.sha256(encoded).hexdigest()[:12]
        save_json(out / filename, payload, compact=True)
        manifest_chunks.append({"file": filename, "hash": chunk_hash, "count": len(chunk_rows), "for_me": is_for_me})
    save_json(out / "jobs-index.json", {"generated_at": iso(now), "total": len(table), "left_out": 0, "score_max": c.score_max(settings), "max_age_days": settings["for_me"]["max_age_days"],
                                        **worth.about(), "chunks": manifest_chunks}, compact=True)
    for group, items in details.items():
        save_json(out / "details" / f"{group}.json", items, compact=True)
    save_json(out / "history.json", stats.load_history(storage), compact=True)
    save_json(out / "health.json", storage.load_doc("health"), compact=True)
    # The trends need no id, title or link. The Applications tab does, to name a job that has closed.
    closed = [{k: j[k] for k in ("id", "title", "url", *trends.CLOSED_FIELDS) if j.get(k) not in (None, "", [])} | {"opened_at": trends.opened_at(j)} for j in map(worth.add, closed)]
    save_json(out / "closed.json", closed, compact=True)
    insights = storage.load_doc("insights")
    save_json(out / "insights.json", {**{k: insights.get(k) for k in ("overviews", "model", "generated_at", "collected_days")},
                                      "started": storage.load_doc("state").get("first_run_at"), "runs": [r["headline"] for r in storage.load_runs(RUNS_SHOWN)]}, compact=True)
    if not publish_applications(storage, out, now) and failed is not None:  # last, so a broken connection cannot affect the other files
        failed.append("applications")
    return jobs


def _tell(storage, jobs, stale, settings, first_run, timeout, now):
    """Send what no message has carried yet, and warn about sources that went quiet, unless `stale` is None. Returns (health entry, jobs waiting to be sent)."""
    outbox, shown, problems = alerts.Outbox(storage, jobs, now, settings["telegram"]["first_load_days"]), [], []

    def send(text, settings):
        problems.append(notify.send_text(text, settings))
        return problems[-1]
    fresh = outbox.pending()
    entry = notify.telegram(fresh, jobs, settings, first_run, timeout, storage, now, shown=shown)
    outbox.mark(fresh if first_run or entry["status"] == "skipped" else shown)
    outbox.save()
    if entry["status"] != "skipped":
        loaded = "" if first_run or outbox.first_load_told == iso(now) else alerts.tell_first_load(jobs, settings, now, send)
        if loaded:  # a merge that is repeated has the time of the first attempt, and must not say it twice
            outbox.first_load_told = iso(now)
            outbox.save()
        warning = alerts.warn_stale(storage, stale, settings, now, send) if stale is not None else ""
        entry["note"] = ". ".join(p for p in (entry["note"], loaded, warning) if p)
        if any(problems):
            entry["status"] = "failed"
    return entry, fresh


def run(only=None, use_jsearch=True, use_notify=True, use_gemini=True, use_workday=True, everything=False, only_workday=False,
        use_boards=True, force_overview=False, dry_run=False):
    settings = load_config("settings.json")
    storage = JsonStorage(DRY_RUN / "data", DRY_RUN / "descriptions") if dry_run else open_storage(DATA, CACHE)
    try:
        with only_run(storage, settings["schedule"]["wait_for_other_run_minutes"], log):
            _run(storage, settings, only, use_jsearch, use_notify, use_gemini, use_workday, everything, only_workday, use_boards, force_overview, dry_run)
    finally:
        storage.close()
        timing.report("the run", log)


class Books:
    """What a run knows before it reads anything: every employer and the saved state of its sources."""

    def __init__(self, storage, now):
        self.known = employers(storage)
        state = storage.load_doc("state")
        self.first_run = not state.get("first_run_at")
        self.state = {**state, "first_run_at": state.get("first_run_at") or iso(now), "last_run_at": iso(now)}
        self.saved = storage.load_doc("health")
        configured = {company_id(x) for x in self.known}
        self.sources = {k: v for k, v in self.saved.get("sources", {}).items() if k in configured}
        for company in self.known:
            entry = self.sources.setdefault(company_id(company), {"name": company["name"], "source": company["source"], "status": "deferred", "note": "not checked yet"})
            entry.setdefault("tracked_since", self.state["first_run_at"] if entry.get("tried_at") or entry.get("checked_at") or entry["note"] != "not checked yet" else iso(now))
        self.features = self.saved.get("features", {})
        self.features["database"] = {"status": "ok", "note": "Postgres"} if storage.name == "Postgres" else {
            "status": "skipped", "note": "DB_SERVICE_URI is not set, using JSON files in the repo"}

    def postpone(self, cooling):
        """Note which employers are left alone until a later time. cooling: {company id: that time}."""
        for company in self.known:
            if until := cooling.get(cid := company_id(company)):
                since = self.sources.get(cid, {}).get("refused_since")
                why = f"has refused us since {since}, asked once a day" if since else "asked us to wait with a bot challenge"
                self.sources[cid] = {**self.sources.get(cid, {}), "name": company["name"], "source": company["source"], "status": "deferred", "seconds": 0,
                                     "note": f"{why}, next try after {until}"}
                log(f"waiting  {company['name']}: next try after {until}")

    def save_sources(self, storage):
        storage.save_doc("health", {**self.saved, "sources": self.sources})


def choose(companies, settings, now, sources, tenants, only=None, everything=False):
    """The employers to read now, and {company id: until when} for those that asked us to wait."""
    if only is not None:
        companies = [x for x in companies if company_id(x) in only]
    slow = [x for x in companies if x["source"] == "workday"]
    companies = [x for x in companies if x["source"] != "workday"]
    due, cooling = workday_due(slow, settings, now, sources, tenants, everything or only is not None)
    if only is None and not everything:
        cooling.update({company_id(x): until for x in companies if (until := resting(x, settings, now, sources))})
        companies = due_companies(companies, settings, now, sources)
    for company in companies:
        if company["source"] in LISTED_IN_STEPS and (until := tenants.next_try(urlsplit(api_url(company)).hostname)):
            cooling[company_id(company)] = until
    return [x for x in companies if company_id(x) not in cooling] + due, cooling


def note_jsearch(features, entry, now):
    before = (features.get("jsearch") or {}).get("last_success")
    features["jsearch"] = {**entry, "last_success": iso(now) if entry["status"] == "ok" else before}


def _run(storage, settings, only, use_jsearch, use_notify, use_gemini, use_workday, everything, only_workday, use_boards, force_overview, dry_run):
    now = now_utc()
    if only_workday:
        settings["http"] = {**settings["http"], **settings["workday"]["own_run"]}
        settings["schedule"] = {**settings["schedule"], **settings["workday"]["own_schedule"]}
        use_jsearch = use_boards = False
    books = Books(storage, now)
    companies = books.known
    if only_workday or not use_workday:
        companies = [x for x in companies if (x["source"] == "workday") == only_workday]
    tenants = Tenants(storage, settings["workday"], log=log)
    companies, cooling = choose(companies, settings, now, books.sources, tenants, only, everything)
    books.postpone(cooling)
    texts = dict(storage.load_doc("unread").get("texts", {}))
    board_health = books.saved.get("boards", [])
    side = [] if only_workday else [lambda: fetch_jsearch(storage, settings, now, use_jsearch, texts), lambda: fetch_boards(storage, settings, now, books.known, use_boards, board_health)]
    results = fetch_companies(storage, companies, settings, now, books.sources, side, texts, tenants, lambda: books.save_sources(storage))
    if not only_workday:
        jsearch_entry, board_health = results
        note_jsearch(books.features, jsearch_entry, now)
    finish(storage, settings, now, books, board_health, texts, use_notify, use_gemini, only_workday, force_overview, dry_run)


def _attempt(name, work, otherwise):
    """Run a part that talks to an outside service. An error nobody expected there fails that part only, unless it is the database."""
    try:
        return work()
    except StorageError:
        raise
    except Exception as exc:
        log(f"{name} stopped with an error ({type(exc).__name__}).")
        return otherwise({"status": "failed", "note": type(exc).__name__})


def finish(storage, settings, now, books, board_health, texts, use_notify=True, use_gemini=True, only_workday=False, force_overview=False, dry_run=False, facts=None):
    """Everything after the reading: the model, the trends, the messages and the page.

    Returns the names of the parts that failed, and of those that only ran out of quota. Neither stops the others. A database that
    fails is raised. The dict `facts` gets what the summary of the run needs.
    """
    saved, sources, features, state, first_run = books.saved, books.sources, books.features, books.state, books.first_run
    storage.save_doc("health", {**saved, "sources": sources, "features": features, "boards": board_health})  # what was checked counts even if the rest fails

    timeout = (settings["http"]["timeout_connect"], 120)
    gemini = Gemini(settings["gemini"], storage, timeout)
    with timing.phase("list the jobs", storage):
        close_unseen(storage, settings, (features.get("jsearch") or {}).get("last_success"))
        close_by_date(storage, settings, now)
        retire(storage, now, sources)
        jobs = open_jobs(storage, settings, now)
    skipped = {"status": "skipped", "note": "turned off for this run"}
    if use_gemini:
        with timing.phase("Gemini", storage) as notes:
            features["enrichment"], saved_readings = _attempt("Gemini", lambda: read_with_model(storage, gemini, jobs, texts, settings, now), lambda bad: (bad, True))
            notes += [f"{sum(gemini.sent.values())} requests", f"{sum(j['id'] in texts for j in jobs)} postings queued"]
        if saved_readings:
            with timing.phase("list the jobs again", storage):
                jobs = open_jobs(storage, settings, now)
    else:
        features["enrichment"] = skipped
    keep_unread(storage, jobs, texts)

    with timing.phase("trends", storage):
        stats.save_snapshot(storage, jobs, now.date().isoformat())
        closed = closed_jobs(storage, jobs, now)
        figures = trends.compute(jobs + closed, now, state["first_run_at"])
    added = sum(j["first_seen"] == iso(now) for j in jobs)
    insights = storage.load_doc("insights")
    if use_gemini:
        with timing.phase("overview", storage):
            insights, features["gemini"] = _attempt("The overview", lambda: trends.write_overview(gemini, figures, insights, now, added, force_overview, log), lambda bad: (insights, bad))
            storage.save_doc("insights", insights)
        if gemini.key:
            log(f"Gemini use. {gemini.report()}")
            features["gemini"]["use"] = gemini.report()
            features["gemini"]["requests"] = sum(gemini.sent.values())
    else:
        features["gemini"] = skipped
    storage.save_run(iso(now), {"at": iso(now), "headline": trends.headline(iso(now), figures), "new_jobs": added, **figures,
                                "overview_from": insights.get("generated_at"), "model": insights.get("model"),
                                **({"overviews": insights["overviews"]} if insights.get("generated_at") == iso(now) else {})})
    stale = alerts.flag_stale(sources, settings, now)
    with timing.phase("Telegram", storage):
        features["telegram"], fresh = (skipped, []) if not use_notify or dry_run else _attempt(
            "Telegram", lambda: _tell(storage, jobs, stale, settings, first_run, timeout, now), lambda bad: (bad, []))
    with timing.phase("vectors", storage) as notes:
        features["vectors"] = skipped if dry_run else _attempt("Vectors", lambda: vectors.sync_vectors(storage, jobs, log=log), lambda bad: bad)
        notes.append(f"{features['vectors'].get('upserted', 0)} jobs sent")

    storage.save_doc("health", {"updated_at": iso(now), "sources": sources, "features": features, "boards": board_health})
    storage.save_doc("state", state)
    failed = [name for name in ("jsearch", "enrichment", "gemini", "telegram", "vectors") if (features.get(name) or {}).get("status") == "failed"]
    out_of_quota = [name for name in ("enrichment", "gemini") if features[name].get("out_of_quota")]
    failed = [name for name in failed if name not in out_of_quota or name == "enrichment"]  # its status is "failed" only after real errors
    with timing.phase("build the page", storage):
        publish(storage, settings, now, jobs, failed, closed)
    if facts is not None:
        facts.update(jobs=jobs, features=features, sources=sources, boards=board_health, stale=stale, gemini=gemini)
    if storage.name == "Postgres" and os.environ.get("GITHUB_ACTIONS"):
        # The data is in the database. This small file gives each run something to commit, which keeps the schedule
        # of radar-backup.yml alive. Local runs leave it alone, so they never get in the way of git pull.
        save_json(DATA / "last_run.json", {"finished": iso(now), "open_jobs": len(jobs), "for_me": sum(j["for_me"] for j in jobs)})
    # Workday employers are read by hand, so the main run does not list them as failures of its own.
    bad = [f"{s['name']} ({s['status']})" for s in sources.values() if s["status"] != "ok" and (only_workday or not alerts.local_only(s))]
    if not only_workday and any(alerts.local_only(s) for s in stale.values()):
        log("Workday sources are due for a local run.")
    log(f"Done: {len(jobs)} open jobs, {added} new, {sum(j['for_me'] for j in jobs)} for you, {len(fresh)} not sent before. Telegram: {features['telegram']['note']}. "
        f"Postings read: {features['enrichment']['note']}. Overview: {features['gemini']['note']}. Not ok: {', '.join(bad) or 'none'}")
    return failed, [name for name in out_of_quota if name not in failed]
