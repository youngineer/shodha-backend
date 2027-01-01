"""One Telegram message per scheduled run: what it found, what went wrong and how long it took.

The second half of the merge saves the numbers in the database, and the last job of the workflow sends them when everything else is
over. That job asks GitHub how the steps ended, so it also speaks up when a run stops early. The repo is public, and so are its logs,
outputs and artifacts. The numbers are in none of them.

Jobs are counted as the page counts them: a posting with its copies is one entry. The ids on the last finished page are kept as short
hashes, and the next run is compared with them.
"""
import base64
import hashlib
import json
import os
import re
import time
from collections import Counter
from datetime import datetime, timedelta, timezone

import requests

from . import alerts, message, notify, vectors
from .util import iso, now_utc, secret

NUMBERS, PAGE = "run_summary", "summary_page"  # documents: the numbers of the latest run with its page, and the last page that went online
VERSION = 1
SHORT = 8  # characters of a hash. 48 bits, so two of 30,000 ids are the same once in hundreds of thousands of runs
SLACK = timedelta(days=1)  # a local run dates its jobs by its start, which can be before the last page. Closing and coming back takes longer
NEARLY = 0.8  # the share of a free limit from which it is mentioned
STEP_REST, STEP_FIRST, STEP_FINAL = "Search, ask the model, send the messages and build the final page", "Publish the first page", "Publish the final page"
STEP_MARK = "Fail the run if a part failed"  # it only repeats what the warnings say
BAD = ("failure", "cancelled", "timed_out")


# Counting

def short(job_id):
    return base64.urlsafe_b64encode(hashlib.sha256(job_id.encode()).digest()[:6]).decode()


def entries(jobs):
    """The entries of a page as one text: the hashes of an entry side by side, the entries with a space between."""
    return " ".join("".join(short(x) for x in (job["id"], *job.get("also", ()))) for job in jobs)


def _sets(text):
    return [{entry[n:n + SHORT] for n in range(0, len(entry), SHORT)} for entry in text.split()]


def compare(last, jobs, closed_ids):
    """How the page got from the entries of `last` to `jobs`. closed_ids: ids of listings closed since then.

    before + new + reopened + split - closed - removed - joined == now, whatever happened in between.
    """
    was, now = _sets(last["entries"]), _sets(entries(jobs))
    old, current = {x: n for n, ids in enumerate(was) for x in ids}, set().union(*now)
    recent = iso(datetime.strptime(last["run_at"], "%Y-%m-%dT%H:%M:%SZ") - SLACK)
    closed_ids = {short(x) for x in closed_ids}
    found = {"before": len(was), "new": 0, "reopened": 0, "closed": 0, "removed": 0, "split": 0, "joined": 0, "now": len(now)}
    fresh, group = Counter(), list(range(len(was)))  # entries of the last page that share an entry now belong to one group

    def top(n):
        while group[n] != n:
            group[n] = group[group[n]]
            n = group[n]
        return n
    kept = []
    for job, ids in zip(jobs, now):
        if before := {old[x] for x in ids if x in old}:
            first, *others = before
            for other in others:
                group[top(other)] = top(first)
            kept.append(first)
        elif job["first_seen"] > recent:
            found["new"] += 1
            fresh[job["company"]] += 1
        else:
            found["reopened"] += 1
    size = Counter()
    for n, ids in enumerate(was):
        if ids & current:
            size[top(n)] -= 1
        else:
            found["closed" if ids & closed_ids else "removed"] += 1
    size.update(Counter(top(n) for n in kept))
    found["split"], found["joined"] = sum(n for n in size.values() if n > 0), -sum(n for n in size.values() if n < 0)
    return {**found, "employers": sorted(fresh.items(), key=lambda x: (-x[1], x[0].lower()))[:5]}


# Collecting, at the end of the second half

def _sources(sources, run_at, planned):
    """How this run got on with the employers it meant to read."""
    tried = {cid: x for cid, x in sources.items() if cid in planned and x.get("tried_at") == run_at and x["status"] != "deferred"}
    counts = Counter(x["status"] for x in tried.values())
    return {"checked": len(tried), "ok": counts["ok"], "failed": counts["failed"], "waiting": len(planned) - len(tried),
            "partial": len(tried) - counts["ok"] - counts["failed"], "names": sorted((x["name"] for x in tried.values() if x["status"] == "failed"), key=str.lower)}


def _gemini(gemini, entry):
    if not gemini.key:
        return None
    return {"read": entry.get("read"), "queued": entry.get("queued"),
            "left": [[use, gemini.left_today(role), gemini.config[role]["requests_per_day"]] for role, use in (("jobs", "reading postings"), ("overview", "the overview"))]}


def free_limits(entry):
    """Cloudflare's free limits that are nearly used up, in words. entry: the health entry of the vectors.

    Only what the runs use is known. Searches by meaning on the page cost a little more.
    """
    found = (("Workers AI", entry.get("neurons_today") or 0, vectors.FREE_NEURONS_PER_DAY, "Neurons today, by our cautious estimate"),
             ("Vectorize", (entry.get("indexed") or 0) * vectors.DIMENSIONS, vectors.FREE_STORED_DIMENSIONS, "stored dimensions"))
    return [f"{name}: {100 * used / limit:.0f}% of the free limit used ({used:,.0f} of {limit:,} {unit})" for name, used, limit, unit in found if used >= NEARLY * limit]


def collect(storage, settings, now, planned, facts, warnings=()):
    """The numbers of this run. facts: what pipeline.finish left. warnings: plain sentences, shown as they are."""
    features, sources, jobs = facts["features"], facts["sources"], facts["jobs"]
    last = storage.load_doc(PAGE)
    if last.get("version") != VERSION:
        last = {}
    if last:
        since = iso(datetime.strptime(last["run_at"], "%Y-%m-%dT%H:%M:%SZ") - SLACK)
        counts = {**compare(last, jobs, [j["id"] for j in storage.closed_jobs(since)]), "since": last["run_at"]}
    else:
        counts = {"now": len(jobs)}
    stale = sum(not alerts.local_only(x) for x in facts["stale"].values())
    warnings = [*warnings, *(f"The board {x['name']} could not be read: {x.get('note')}" for x in facts["boards"] if x["status"] == "failed"),
                *([f"{stale} source{'s have' if stale != 1 else ' has'} had no complete check for {settings['staleness']['warn_after_hours']} hours"] if stale else [])]
    return {"jobs": counts, "sources": _sources(sources, iso(now), planned), "gemini": _gemini(facts["gemini"], features["enrichment"]),
            "limits": free_limits(features["vectors"]), "warnings": warnings}


def keep(storage, settings, now, planned, facts, warnings, log=print):
    """Save the numbers for the last job. Only for runs on GitHub with a database: JSON storage is public. Never raises, a page matters more."""
    if storage.name != "Postgres" or not os.environ.get("GITHUB_RUN_ID"):
        return
    try:
        storage.save_doc(NUMBERS, {"version": VERSION, "run_id": os.environ["GITHUB_RUN_ID"], "saved_at": iso(now_utc()), "run_at": iso(now),
                                   "numbers": collect(storage, settings, now, planned, facts, warnings), "entries": entries(facts["jobs"])})
    except Exception as exc:
        log(f"The numbers for the summary were not saved ({type(exc).__name__}).")


# What GitHub says about the run

def read_jobs(get=requests.get, sleep=time.sleep):
    """{job name: its latest execution in this run}. Waits a little until GitHub has noted the end of the merge."""
    url = f"{os.environ.get('GITHUB_API_URL', 'https://api.github.com')}/repos/{os.environ['GITHUB_REPOSITORY']}/actions/runs/{os.environ['GITHUB_RUN_ID']}/jobs"
    headers = {"Accept": "application/vnd.github+json", "Authorization": f"Bearer {secret('GITHUB_TOKEN')}"}
    found = {}
    for attempt in range(5):
        if attempt:
            sleep(5)
        try:
            page, listed = 1, []
            while True:
                answer = get(url, headers=headers, params={"filter": "all", "per_page": 100, "page": page}, timeout=(10, 30))
                if answer.status_code != 200:
                    raise ValueError
                more = answer.json()["jobs"]
                listed += more
                if len(more) < 100:
                    break
                page += 1
            found = {x["name"]: x for x in sorted(listed, key=lambda x: x.get("run_attempt") or 1)}
        except (requests.RequestException, ValueError, KeyError, TypeError):
            continue
        if found.get("merge", {}).get("status", "completed") == "completed":
            break
    return found


def _time(text):
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def _step(job, name):
    return next((x for x in job.get("steps") or () if x["name"] == name), {})


def _bad_steps(job):
    return [x["name"] for x in job.get("steps") or () if x.get("conclusion") in BAD and x["name"] != STEP_MARK]


def _belongs(doc, merge):
    """Whether these numbers were saved by this very execution of the merge, and not by an earlier run or attempt."""
    try:
        return (doc.get("version") == VERSION and doc["run_id"] == os.environ["GITHUB_RUN_ID"]
                and _time(merge["started_at"]) - timedelta(minutes=2) <= _time(doc["saved_at"]) <= _time(merge["completed_at"]) + timedelta(minutes=2))
    except (KeyError, TypeError, ValueError):
        return False


def _times(jobs):
    """(seconds until the first page was online or None, seconds until the merge was over), counted from the start of the first machine."""
    merge = jobs["merge"]
    start = min((_time(x["started_at"]) for x in jobs.values() if x.get("started_at") and x.get("run_attempt") == merge.get("run_attempt")), default=_time(merge["started_at"]))
    first = _step(merge, STEP_FIRST)
    return ((_time(first["completed_at"]) - start).total_seconds() if first.get("conclusion") == "success" else None,
            (_time(merge["completed_at"]) - start).total_seconds())


# The words

def _count(n, one, many=None):
    return f"{n:,} {one if n == 1 else many or one + 's'}"


def _minutes(seconds):
    return "less than a minute" if seconds < 30 else _count(round(seconds / 60), "minute")


def _job_lines(counts):
    if "before" not in counts:
        return [f"Now: {counts['now']:,}", "There is no earlier page to compare with yet. The next summary has the changes."]
    lines = [f"Before: {counts['before']:,}", f"New: +{counts['new']:,}", f"Reopened: +{counts['reopened']:,}", f"Closed: -{counts['closed']:,}"]
    lines += [f"{label}: {sign}{counts[key]:,}" for key, sign, label in (
        ("removed", "-", "No longer followed"), ("split", "+", "Repeats now shown apart"), ("joined", "-", "Repeats merged into one")) if counts[key]]
    return [*lines, f"<b>Now: {counts['now']:,}</b>"]


def _source_lines(found):
    parts = [f"{found[key]:,} {label}" for key, label in (("ok", "complete"), ("partial", "in part"), ("failed", "failed")) if found[key] or key == "failed"]
    lines = [f"Checked {found['checked']:,}: {', '.join(parts)}"]
    if found["names"]:
        more = len(found["names"]) - 5
        lines.append("Failed: " + ", ".join(message.clean(x, 40) for x in found["names"][:5]) + (f" and {more:,} more" if more > 0 else ""))
    if found["waiting"]:
        lines.append(f"Not reached, first in line next time: {found['waiting']:,}")
    return lines


def _gemini_lines(found):
    lines = [] if found["queued"] is None else ["No new postings to read"] if not found["queued"] else [f"Read {found['read']:,} of {_count(found['queued'], 'posting')}"]
    return lines + ["Requests left today: " + ", ".join(f"{left:,} of {limit:,} for {use}" for use, left, limit in found["left"])]


def _links(settings):
    run = f"{os.environ.get('GITHUB_SERVER_URL', 'https://github.com')}/{os.environ['GITHUB_REPOSITORY']}/actions/runs/{os.environ['GITHUB_RUN_ID']}"
    return f"{message.link(message.site_url(settings), 'Open the page')} · {message.link(run, 'See the run')}"


def full_message(numbers, settings, first, total, failed, warnings=()):
    """The summary of a run whose final page is online. failed: whether GitHub shows the run as failed."""
    blocks = [["<b>Job Radar: finished, with failures</b>" if failed else "<b>Job Radar: finished</b>"], ["<b>Jobs on the page</b>", *_job_lines(numbers["jobs"])]]
    if numbers["jobs"].get("employers"):
        blocks.append(["<b>Most new jobs</b>", *(f"{message.clean(name, 60)}: {n:,}" for name, n in numbers["jobs"]["employers"])])
    blocks.append(["<b>Sources</b>", *_source_lines(numbers["sources"])])
    if numbers["gemini"]:
        blocks.append(["<b>Gemini</b>", *_gemini_lines(numbers["gemini"])])
    if numbers["limits"]:
        blocks.append(["<b>Close to a free limit</b>", *(message.clean(x, 200) for x in numbers["limits"])])
    blocks.append(["<b>Time</b>", f"First page after {_minutes(first)}" if first is not None else "The first page was not published, only the final one", f"Whole run {_minutes(total)}"])
    warnings = [message.clean(x, 200) for x in (*numbers["warnings"], *warnings)]
    if warnings:
        blocks.append(["<b>Warnings</b>", *(f"- {x}" for x in warnings[:10]), *([f"- and {len(warnings) - 10} more, see the run"] if len(warnings) > 10 else [])])
    return "\n\n".join("\n".join(block) for block in [*blocks, [_links(settings)]])


def short_message(results, jobs, settings):
    """A run without a final page, or one whose numbers cannot be read. results: {job: how it ended}, from the workflow itself."""
    broken = next((name for name in ("prepare", "merge", "scrape") if results.get(name) in BAD), None)
    if not broken:
        return "\n\n".join(["<b>Job Radar: finished</b>", "The page is online, but the numbers of this run could not be read.", _links(settings)])
    job = jobs.get(broken, {})
    names = _bad_steps(job) if broken != "scrape" else [name for name, x in jobs.items() if name.startswith("scrape") and x.get("conclusion") in BAD]
    lines = [f"Failed step: {message.clean(names[0], 120)}" if names else f"Failed job: {broken}"]
    if broken == "scrape" or broken == "merge" and _step(job, STEP_FINAL).get("conclusion") == "success":
        lines.append("The page is online, but the numbers of this run could not be read.")
    elif names and names[0] in (STEP_FIRST, STEP_FINAL):
        lines.append("This step also checks that the page is private, so look at the run soon.")
    elif _step(job, STEP_FIRST).get("conclusion") == "success":
        lines.append("The first page of this run is online, the final one is not.")
    elif jobs:
        lines.append("The page still shows the run before.")
    return "\n\n".join(["<b>Job Radar: failed</b>", "\n".join(lines), _links(settings)])


# Sending, in the last job

def send(settings, open_db, log=print, get=requests.get, sleep=time.sleep, post=notify.send_text):
    """Send the summary of this run on GitHub. Returns False when it did not arrive or the database failed. Logs no number and no name.

    open_db: a function that returns the storage, or None without a database.
    """
    if not os.environ.get("GITHUB_RUN_ID"):
        log("The summary is only for runs on GitHub.")
        return False
    if not secret("TELEGRAM_BOT_TOKEN") and not secret("TELEGRAM_CHAT_ID"):
        log("No summary: Telegram is not set up.")
        return True
    results = {name: x["result"] for name, x in json.loads(os.environ["NEEDS"]).items()}
    database = bool(secret("DB_SERVICE_URI"))
    jobs, storage, doc, text = read_jobs(get, sleep), None, {}, ""
    try:
        merge = jobs.get("merge", {})
        complete = results.get("merge") in ("success", "failure") and all(_step(merge, name).get("conclusion") == "success" for name in (STEP_REST, STEP_FINAL))
        if complete:
            try:
                storage = open_db()
                doc = storage.load_doc(NUMBERS) if storage else {}
                if _belongs(doc, merge):
                    warnings = [f"The step \"{x}\" failed" for x in _bad_steps(merge)]
                    warnings += [f"The machine \"{name}\" did not finish" for name, x in jobs.items() if name.startswith("scrape") and x.get("conclusion") in BAD]
                    text = full_message(doc["numbers"], settings, *_times(jobs), any(x in BAD for x in results.values()), warnings)
            except Exception as exc:  # the short message still can go out
                log(f"The numbers of the run could not be read ({type(exc).__name__}).")
        worked = bool(text)
        problem = post(text or short_message(results, jobs, settings), settings, silent=worked and not any(x in BAD for x in results.values()))
        if worked:  # also when Telegram refused: the page is online, so the next run is compared with it
            try:
                storage.save_doc(PAGE, {"version": VERSION, "run_at": doc["run_at"], "entries": doc["entries"]})
            except Exception as exc:
                worked = False
                log(f"This page was not noted for the next comparison ({type(exc).__name__}).")
    finally:
        if storage:
            storage.close()
    # Telegram's own words can quote the message, so only the first part is public.
    log(f"The summary was not sent: {re.split(r'[.:]', problem)[0]}." if problem else "Summary sent.")
    if lost := complete and database and not worked:
        log("The database did not save or return what the summary needs.")
    return not problem and not lost
