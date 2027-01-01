"""The scheduled run in three stages, so that several machines read the employers side by side.

prepare  opens the database once and writes what the readers need to know: which employers are due, and how far each one was read.
scrape   reads one shard of employers. No database, no model, no messages. It runs the same code as a normal run on that
         snapshot and records what the sites answered.
merge    opens the database once and plays the recordings back through the same code. So every rule about closing jobs,
         cooldowns and first readings holds here too, and builds the page. The second half then does the rest of a normal run:
         model, messages, final page.

The files between the stages are artifacts of a public repo, which anyone can download. The snapshot copies named fields only, and
publicly() refuses a file that holds a secret.
"""
import gzip
import json
import os
import re
import threading
import time
import zlib
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import unquote, urlsplit

from . import classify as c
from . import pipeline, summary as run_summary, timing
from .http import FetchError, Http, LaneStopped
from .lease import only_run
from .sources import LISTED_IN_STEPS, a16z, api_url, company_id
from .sources.listing import Listing
from .storage import JsonStorage, StorageError, open_storage
from .tenants import Tenants
from .util import SECRET_NAMES, iso, load_config, now_utc, redact, secret

VERSION = 1  # raise it when the files change shape

# Each platform is in one shard only, because a platform counts all our requests together. The matrix in radar.yml has the same names.
SHARDS = {
    "eightfold": ("eightfold",),  # one firewall guards them all, so they are never split
    "greenhouse": ("greenhouse",),
    "ashby-lever": ("ashby", "lever"),
    "successfactors": ("successfactors",),
    "large-sites": ("oracle", "phenom", "sitemap", "avature", "taleo", "google"),
    "small-boards": ("teamtailor", "bamboohr", "workable", "personio", "recruitee", "breezy", "jazzhr", "jobvite", "smartrecruiters",
                     "bytedance", "shopee", "grab", "careersgov", "hackernews", "tokyodev"),
}
BOARDS_SHARD = "small-boards"  # also reads the VC boards and looks up employers met on job boards
BOARD_DOC = "workday_board_"  # tenants.Board saves how far a list was read under this name and the company id
TEXTS = "texts.json.gz"  # what the first half of a merge leaves for the model. Stays on the machine, never an artifact
GRACE_SECONDS = 180  # after the time budget a company that was started may go on for this long

# The only fields that leave the database. "ai", "fit" and everything about applications stay there.
JOB_FIELDS = ("title", "list_title", "url", "path", "posted_at", "first_seen", "last_seen", "closed_at", "desc_complete", "version", "text_hash")
COMPANY_FIELDS = ("jobs", "skipped", "skipped_version")
HEALTH_FIELDS = ("name", "source", "status", "listed", "reported", "open_jobs", "drop_since", "empty_since", "refused_since", "last_success", "checked_at", "tried_at", "tracked_since")
HOST_FIELDS = ("challenges", "next_try", "last_challenge", "robots", "robots_at")
FEED_FIELDS = ("checked", "name", "source", "slug", "instance", "investors", "batch", "about", "company_type")


class BadFile(Exception):
    """A file from another stage that cannot be used."""


def shard_of(company):
    """The shard of an employer, or None for Workday, which no scheduled run reads."""
    if company["source"] == "workday":
        return None
    return next((name for name, sources in SHARDS.items() if company["source"] in sources), BOARDS_SHARD)


def partition(companies):
    """{shard: its employers}. Stops when an Eightfold site would be read outside its shard."""
    found = {name: [] for name in SHARDS}
    for company in companies:
        if name := shard_of(company):
            host = urlsplit(api_url(company)).hostname or ""
            if name != "eightfold" and (host == "eightfold.ai" or host.endswith(".eightfold.ai")):
                raise ValueError(f"{company['name']} is an Eightfold site, so its source has to be eightfold")
            found[name].append(company)
    return found


# Files

def _secrets():
    """Secret values, and the parts of the database address that are secret on their own."""
    values = {secret(name) for name in SECRET_NAMES}
    address = urlsplit(secret("DB_SERVICE_URI"))
    values |= {address.password or "", unquote(address.password or ""), address.hostname or ""}
    return {v for v in values if len(v) >= 6 and v not in ("localhost", "127.0.0.1")}


def publicly(value):
    """The JSON text of a value, unless it holds a secret. The message does not say which one."""
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    if any(v in text or json.dumps(v, ensure_ascii=False)[1:-1] in text for v in _secrets()):
        raise BadFile("A file for the next stage would have held a secret, so it was not written.")
    return json.dumps(value, separators=(",", ":"))  # plain ASCII, because half an emoji in a title cannot be written as UTF-8


def write_state(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(gzip.compress(publicly({"version": VERSION, **value}).encode()))


def read_state(path):
    try:
        value = json.loads(gzip.decompress(path.read_bytes()))
    except (OSError, EOFError, ValueError, zlib.error):
        raise BadFile(f"{path.name} is missing or damaged") from None
    if not isinstance(value, dict) or value.get("version") != VERSION:
        raise BadFile(f"{path.name} was written by another version")
    return value


class Recording:
    """The result of a shard: one compressed JSON line per finished employer.

    Every line is a gzip file of its own with a checksum, so a machine that is stopped halfway leaves all finished lines readable.
    """

    def __init__(self, path, shard, run_at):
        self.path, self._lock = path, threading.Lock()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"")
        self.add("start", version=VERSION, shard=shard, run_at=run_at)

    def add(self, kind, **values):
        data = gzip.compress((publicly({"kind": kind, **values}) + "\n").encode())
        with self._lock, open(self.path, "ab") as f:
            f.write(data)


def read_recording(path, shard, run_at):
    """The lines after the first. Reading ends at the first damaged one. Raises BadFile when nothing can be used."""
    lines = []
    try:
        with gzip.open(path, "rt", encoding="utf-8") as f:
            for text in f:
                line = json.loads(text)
                if not isinstance(line, dict) or not isinstance(line.get("kind"), str):
                    break
                lines.append(line)
    except (OSError, EOFError, ValueError, zlib.error):
        pass
    if not lines:
        raise BadFile("no result, or a damaged one")
    first = lines[0]
    if first["kind"] != "start" or first.get("version") != VERSION:
        raise BadFile("the result was written by another version")
    if first.get("shard") != shard or first.get("run_at") != run_at:
        raise BadFile("the result belongs to another run")
    return lines[1:]


# Prepare

def _only(entry, fields):
    return {k: entry[k] for k in fields if entry.get(k) is not None}


def prepare(out, only=None, everything=False, dry_run=False):
    """Write plan.json.gz and one snapshot per shard. Reads the database and changes nothing in it, so it needs no lease."""
    out, settings, now = Path(out), load_config("settings.json"), now_utc()
    storage = _storage(dry_run)
    try:
        books = pipeline.Books(storage, now)
        tenants = Tenants(storage, settings["workday"])
        due, cooling = pipeline.choose([x for x in books.known if x["source"] != "workday"], settings, now, books.sources, tenants, only, everything)
        shards = partition(due)
        ids = [company_id(x) for x in due]
        saved = storage.outlines(ids, JOB_FIELDS)
        titles = storage.description_titles([company_id(x) for x in due if hasattr(pipeline.ADAPTERS[x["source"]], "describe")])
        feeds, links, turns = storage.load_doc("startup_feeds").get("feeds", {}), storage.employer_links(), storage.load_doc("boards")
        for name, companies in shards.items():
            docs = {}
            for company in companies:
                if company["source"] in LISTED_IN_STEPS and (board := storage.load_doc(key := f"{BOARD_DOC}{company_id(company)}")):
                    docs[key] = board
            hosts = {urlsplit(api_url(x)).hostname for x in companies if x["source"] in LISTED_IN_STEPS}
            docs["workday"] = {"hosts": {h: _only(e, HOST_FIELDS) for h, e in tenants.hosts.items() if h in hosts}}
            state = {"shard": name, "run_at": iso(now), "companies": companies, "docs": docs,
                     "saved": {cid: _only(saved[cid], COMPANY_FIELDS) for x in companies if (cid := company_id(x)) in saved},
                     "titles": {cid: titles[cid] for x in companies if titles.get(cid := company_id(x))},
                     "health": {cid: _only(books.sources[cid], HEALTH_FIELDS) for cid in map(company_id, companies)}}
            if name == BOARDS_SHARD:
                docs["startup_feeds"] = {"feeds": {k: _only(v, FEED_FIELDS) for k, v in feeds.items()}}
                docs["boards"] = _only(turns, ("a16z",))
                state["links"] = links
                state["boards"] = only is None
            write_state(out / f"{name}.json.gz", state)
        write_state(out / "plan.json.gz", {"run_at": iso(now), "shards": {name: [company_id(x) for x in companies] for name, companies in shards.items()}, "cooling": cooling})
    finally:
        storage.close()
    pipeline.log("Due now: " + ", ".join(f"{name} {len(companies)}" for name, companies in shards.items()) + f". {len(cooling)} asked us to wait.")


def _storage(dry_run):
    return JsonStorage(pipeline.DRY_RUN / "data", pipeline.DRY_RUN / "descriptions") if dry_run else open_storage(pipeline.DATA, pipeline.CACHE)


# Scrape

class Snapshot:
    """Stands in for the database while a shard is read. Writes stay in memory."""

    name = "snapshot"

    def __init__(self, state, on_doc=lambda name, value: None):
        self.docs, self.links, self._on_doc = dict(state["docs"]), state.get("links", []), on_doc
        self.companies = state["saved"]
        for cid, value in self.companies.items():
            for ext_id, job in value["jobs"].items():
                job.update(id=f"{cid}:{ext_id}", source=cid.split("-", 1)[0], closed_at=job.get("closed_at"), desc_complete=job.get("desc_complete", False), version=job.get("version"))
        # The text itself stayed behind. Knowing that it is saved is enough to not ask for it again.
        self.texts = {cid: {k: {"title": title, "description": "", "locations": [], "posted_at": None} for k, title in found.items()} for cid, found in state["titles"].items()}

    def load_company(self, cid):
        return self.companies.get(cid, {})

    def save_company(self, cid, value):
        pass

    def load_descriptions(self, cid):
        return dict(self.texts.get(cid, {}))

    def save_descriptions(self, cid, items):
        pass

    def load_doc(self, name):
        return self.docs.get(name, {})

    def save_doc(self, name, value):
        self.docs[name] = value
        self._on_doc(name, value)

    def open_jobs(self):
        return self.links


def _lighten(raw, old, by_title):
    """A posting as it is recorded. One that the rules leave out keeps only its id and title, which is what merge needs to know that it is listed.

    `by_title`: the platform lists jobs without text, so a title that the rules leave out is never looked at again.
    `old` is the saved job. When nothing changed since, the rules need not be asked again, which is the slow part.
    """
    if raw.get("description"):
        unchanged = old and old.get("version") == c.CLASSIFIER_VERSION and old.get("text_hash") == pipeline.text_hash(raw)
        if not unchanged and c.classify(raw["title"], raw["description"]) is None:
            return {"ext_id": raw["ext_id"], "title": raw["title"], "description": "", "irrelevant": True}
    elif by_title and not c.track_from_title(raw["title"]):
        return {"ext_id": raw["ext_id"], "title": raw["title"], "description": None}
    return raw


def _failure(exc):
    if isinstance(exc, FetchError):
        return {"error": str(exc), "status": exc.status, "stopped": isinstance(exc, LaneStopped)}
    return {"error": type(exc).__name__, "broken": True}


def _fail(tape):
    if tape.get("broken"):  # the health entry names the type, as in a normal run
        raise type(tape["error"], (Exception,), {})()
    raise (LaneStopped if tape["stopped"] else FetchError)(tape["error"], tape["status"])


class Recorder:
    """A platform's adapter that also writes down what the site answered."""

    def __init__(self, adapter, saved=()):
        self._adapter, self._saved, self.tape = adapter, dict(saved), {"texts": {}}
        if hasattr(adapter, "describe"):
            self.describe = self._describe

    def fetch(self, company, http, config=None, *board):
        try:
            listing = self._adapter.fetch(company, http, config, *board)
            jobs, complete = listing
            self.tape["list"] = {"jobs": [_lighten(x, self._saved.get(x["ext_id"]), hasattr(self._adapter, "describe")) for x in jobs], "complete": bool(complete), **{k: getattr(listing, k, None) for k in ("reported", "recent_only", "note", "partial")}}
        except Exception as exc:
            self.tape["list"] = _failure(exc)
            raise
        if board and board[0].progress:
            progress, finish = board[0].progress, board[0].finish
            done = getattr(listing, "done", None)
            # An unfinished reading goes on from here. Of a finished one, only the start counts.
            self.tape["progress"] = _only(progress, ("started", "capped")) if done else progress

            def noted(ids, full, waiting):
                self.tape["finish"] = {"ids": list(ids), "full": bool(full)}
                finish(ids, full, waiting)
            board[0].finish = noted
        return listing

    def _describe(self, company, http, path):
        try:
            detail = self._adapter.describe(company, http, path)
        except Exception as exc:
            self.tape["texts"][path] = _failure(exc)
            raise
        self.tape["texts"][path] = {"detail": dict(detail)}
        return detail


def scrape(shard, state_dir, out, minutes=None, limit=None):
    """Read one shard and record it in <out>/<shard>.jsonl.gz. Needs no secret and opens no database."""
    settings, state = load_config("settings.json"), read_state(Path(state_dir) / f"{shard}.json.gz")
    if minutes:
        settings["http"] = {**settings["http"], "time_budget_minutes": minutes}
    now = pipeline.parse_time(state["run_at"])
    recording = Recording(Path(out) / f"{shard}.jsonl.gz", shard, state["run_at"])
    started = time.monotonic()

    def on_doc(name, value):
        """Write down at once what a machine that is stopped in the middle of an employer would lose."""
        if name == "workday":
            recording.add("hosts", hosts=value["hosts"])
        elif name.startswith(BOARD_DOC) and value.get("progress"):
            recording.add("progress", id=name.removeprefix(BOARD_DOC), progress=value["progress"])

    storage = Snapshot(state, on_doc)
    tenants = Tenants(storage, settings["workday"], log=pipeline.log)
    companies = state["companies"][:limit]

    def read(storage, company, http, settings, now, deadline, health, texts=None, sweeps=None):
        tape = Recorder(pipeline.ADAPTERS[company["source"]], storage.load_company(company_id(company)).get("jobs", {}))
        cid, entry = pipeline._run_company(storage, company, http, settings, now, deadline, health, texts, sweeps, tape)
        refused = tenants.hosts.get(urlsplit(api_url(company)).hostname, {}).get("last_challenge", "") >= iso(now)
        result = "waf_challenge" if refused else entry["status"]
        try:
            recording.add("company", id=cid, result=result, seconds=entry["seconds"], tape=tape.tape)
        except (TypeError, ValueError) as exc:  # an answer that is no JSON must not cost the others their results
            recording.add("company", id=cid, result="failed", seconds=entry["seconds"], tape={"list": _failure(exc), "texts": {}})
        return cid, entry

    side = [lambda: _record_boards(storage, settings, now, recording, started + settings["http"]["time_budget_minutes"] * 60)] if state.get("boards") and not limit else []
    pipeline.fetch_companies(storage, companies, settings, now, dict(state["health"]), side, None, tenants, read=read, grace=GRACE_SECONDS)
    recording.add("end", seconds=round(time.monotonic() - started))


def _record_boards(storage, settings, now, recording, stop):
    """Read the VC boards and look up employers. A problem here is noted and stops nothing."""
    try:
        before, tape = dict(storage.load_doc("startup_feeds").get("feeds", {})), {}

        def read_a16z(board, http, *args):
            http = Http(settings["http"], obey_robots=True, halted=lambda: time.monotonic() > stop)
            raws, read, turn, note = a16z.fetch(board, http, *args)
            tape.update(jobs=raws, read=sorted(read), turn=turn)
            return raws, read, turn, note
        entries = pipeline.fetch_boards(storage, settings, now, pipeline.employers(storage), True, (), read_a16z)
        feeds = storage.load_doc("startup_feeds").get("feeds", {})
        recording.add("boards", entries=entries, a16z=tape, feeds={k: v for k, v in feeds.items() if before.get(k) != v})
    except Exception as exc:
        pipeline.log(f"The VC boards were not read ({type(exc).__name__}).")


# Merge

class Player:
    """Answers like the site did when the shard read it."""

    def __init__(self, adapter, tape):
        self._tape = tape
        self._paths = {}
        if hasattr(adapter, "describe"):
            self.describe = self._describe

    def fetch(self, company, http, config=None, board=None):
        tape = self._tape["list"]
        if "error" in tape:
            _fail(tape)
        self._paths = {x["url"]: x.get("path") for x in tape["jobs"] if x.get("url")}
        done, progress, finish = None, self._tape.get("progress"), self._tape.get("finish")
        if board and finish:
            known = {x["ext_id"]: x for x in tape["jobs"]}

            def done(waiting=()):
                board.progress = progress
                board.finish(finish["ids"], finish["full"], {k: known[k] for k in waiting if k in known})
        elif board and progress and "rows" in progress:
            board.progress = progress
            board.save()
        return Listing(tape["jobs"], tape["complete"], tape["reported"], tape["recent_only"], tape["note"] or "", tape["partial"], done)

    def _describe(self, company, http, path):
        tape = self._tape["texts"].get(path)
        if tape is None:
            raise LaneStopped("not asked for in this run")
        if "error" in tape:
            _fail(tape)
        return dict(tape["detail"])

    def stopped(self, url):
        """In place of Http: there is nothing to ask for a posting whose text the shard did not ask for."""
        return self._paths.get(url) not in self._tape["texts"]


def _check_tape(tape):
    """Raise unless a recording has the parts the player uses."""
    listing = tape["list"]
    if "error" not in listing:
        if not all(isinstance(x["ext_id"], str) and isinstance(x["title"], str) and "description" in x for x in listing["jobs"]):
            raise ValueError
        for key in ("complete", "reported", "recent_only", "note", "partial"):
            listing[key]
    if not all("detail" in x or "error" in x for x in tape["texts"].values()):
        raise ValueError


def merge_shard(storage, settings, now, books, name, roster, lines, texts):
    """Play one shard back into the storage. Returns its line for the summary."""
    row = {"shard": name, "status": "ok", "employers": len(roster), "seconds": None, "jobs": 0, "results": {}, "problems": []}
    companies = {company_id(x): x for x in books.known}
    tapes, hosts, unfinished, ended = {}, {}, {}, False
    for line in lines:
        if line["kind"] == "company" and line.get("id") in companies and line["id"] in roster:
            tapes[line["id"]] = line
        elif line["kind"] == "hosts" and isinstance(line.get("hosts"), dict):
            hosts = line["hosts"]
        elif line["kind"] == "progress" and line.get("id") in roster and isinstance(line.get("progress"), dict):
            unfinished[line["id"]] = line["progress"]
        elif line["kind"] == "end":
            ended, row["seconds"] = True, line.get("seconds")
    storage.read_ahead(list(tapes), [cid for cid in tapes if hasattr(pipeline.ADAPTERS[companies[cid]["source"]], "describe")])
    tenants = Tenants(storage, settings["workday"])

    def cool(company):
        """Keep what the shard learned about the employer's host: a cooldown, its end, or its robots.txt."""
        host = urlsplit(api_url(company)).hostname
        if company["source"] in LISTED_IN_STEPS and host in hosts:
            tenants.hosts[host] = {**tenants.hosts.get(host, {}), **hosts[host]}
            tenants.save()

    def count(result, company, note=""):
        row["results"][result] = row["results"].get(result, 0) + 1
        if result not in ("ok", "partial", "waiting", "newer", "lost"):  # a whole lost shard is one line in the table, not a hundred names
            row["problems"].append((company["name"], result, note))

    for cid in roster:
        company = companies.get(cid)
        if not company:  # taken out of the config since
            continue
        previous = books.sources.get(cid, {})
        if (previous.get("tried_at") or "") > iso(now):
            count("newer", company)  # another run has read it since, so this answer is out of date
            continue
        line = tapes.get(cid)
        try:
            if line:
                _check_tape(line["tape"])
        except (KeyError, TypeError, ValueError, AttributeError):
            line = None
            count("damaged", company)
        else:
            if not line:
                count("waiting" if ended else "lost", company)
        if not line:
            if cid in tapes or not ended:  # it may have been asked, and nobody knows what it said
                previous = {k: v for k, v in previous.items() if k != "empty_since"}
            note = "time budget used, next run continues" if ended else "its part of the run did not finish, the next run continues"
            books.sources[cid] = {**previous, "status": "deferred", "note": note, "name": company["name"], "source": company["source"]}
            cool(company)  # it may have been refused just before the machine stopped
            if cid in unfinished:
                storage.save_doc(f"{BOARD_DOC}{cid}", {**storage.load_doc(f"{BOARD_DOC}{cid}"), "progress": unfinished[cid]})
            continue
        player = Player(pipeline.ADAPTERS[company["source"]], line["tape"])
        try:
            with storage.together():
                _, entry = pipeline._run_company(storage, company, player, settings, now, float("inf"), books.sources, texts, None, player)
                cool(company)
        except StorageError as exc:  # one posting the database refuses must not cost the other employers their results
            entry = {**previous, "name": company["name"], "source": company["source"], "status": "failed", "note": redact(exc), "tried_at": iso(now)}
            entry.pop("empty_since", None)
            try:
                cool(company)  # a refusal by the site counts even when its jobs could not be saved
            except StorageError as again:
                pipeline.log(f"  {company['name']}: the cooldown was not saved, {again}")
        entry["seconds"] = line.get("seconds") or 0
        books.sources[cid] = entry
        row["jobs"] += len(line["tape"]["list"].get("jobs", ()))
        count("waf_challenge" if line.get("result") == "waf_challenge" else entry["status"], company, entry["note"])
    row["status"] = "ok" if ended else "cut off"
    return row


def merge_boards(storage, settings, now, saved, line):
    """Save what the boards shard found. Returns the health entries of the boards."""
    before = {b["name"]: b for b in saved}
    if any((b.get("last_success") or "") > iso(now) for b in saved):
        return saved
    tape = line["a16z"]
    kinds = {b["investor"]: b["kind"] for b in load_config("vc_boards.json")["boards"]}
    entries = []
    for entry in line["entries"]:
        last = before.get(entry["name"], {}).get("last_success")
        if entry["status"] != "ok":
            entry["last_success"] = last
        if entry["status"] == "ok" and kinds.get(entry["name"]) == "a16z":
            turns = {**storage.load_doc("boards"), "a16z": tape["turn"]}
            try:
                with storage.together():
                    entry["open_jobs"] = pipeline._save_board(storage, "a16z", entry["name"], tape["jobs"], set(tape["read"]), settings, now, last)
                    storage.save_doc("boards", turns)
            except StorageError as exc:  # like one broken board in a normal run, it must not stop the rest
                entry = {**entry, "status": "failed", "note": redact(exc), "last_success": last}
        entries.append(entry)
    if line["feeds"]:
        doc = storage.load_doc("startup_feeds")
        storage.save_doc("startup_feeds", {**doc, "feeds": {**doc.get("feeds", {}), **line["feeds"]}})
    return entries


def _cell(text):
    return re.sub(r"[|\r\n`<>\[\]@]+", " ", redact(text)).strip()


def _duration(seconds):
    return "-" if seconds is None else f"{int(seconds) // 60}m {int(seconds) % 60:02}s"


def summary(rows, note=""):
    """The table for the page of the run. That page is public, so it holds counts, names and the sites' own refusals only."""
    order = ("ok", "partial", "waiting", "newer", "failed", "deferred", "waf_challenge", "lost", "damaged")
    lines = ["### Shards", "", "| Shard | Status | Duration | Employers | Results | Jobs read | Problems |", "|---|---|---|---:|---|---:|---:|"]
    for row in rows:
        results = ", ".join(f"{row['results'][k]} {k}" for k in order if row["results"].get(k))
        lines.append(f"| {row['shard']} | {_cell(row['status'])} | {_duration(row['seconds'])} | {row['employers']} | {results or '-'} | {row['jobs']} | {len(row['problems'])} |")
    problems = [(row["shard"], *problem) for row in rows for problem in row["problems"]]
    if problems:
        lines += ["", f"<details><summary>{len(problems)} employers with a problem</summary>", ""]
        lines += [f"- {shard}: {_cell(name)}, {result}. {_cell(text)[:160]}" for shard, name, result, text in problems[:60]]
        lines += [f"- and {len(problems) - 60} more"] * (len(problems) > 60) + ["", "</details>"]
    return "\n".join(lines + ([note] if note else [])) + "\n"


def _publish_summary(text):
    if path := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(path, "a", encoding="utf-8", errors="replace") as f:
            f.write(text + "\n")
    for line in filter(None, text.splitlines()):
        pipeline.log(line)


PARTS = {"jsearch": "JSearch", "enrichment": "Gemini (reading postings)", "gemini": "Gemini (overview)", "telegram": "Telegram",
         "vectors": "Vectorize (semantic search)", "applications": "applications"}


# One bad answer from these costs little: the next run does their work. So only a failure in several runs in a row fails the run.
PATIENT = {"jsearch": "jsearch", "enrichment": "gemini", "gemini": "gemini", "vectors": "vectors"}  # both uses of Gemini count as one service
RUNS_IN_A_ROW = 3


def _asked(service, features):
    """Whether this run got answers from a service. A run that had nothing to ask says nothing about it."""
    entry = features.get(service) or {}
    if service == "gemini":
        return entry.get("requests", 0) > 0
    if service == "vectors":
        return entry.get("upserted", 0) + entry.get("deleted", 0) > 0
    return entry.get("status") == "ok" and entry.get("ran", False)


def weigh_failures(storage, now, failed, out_of_quota, features):
    """Count failures in a row by service. Returns (parts that fail the run, {part that only warrants a warning: failures in a row}).

    A run without an answer of either kind, or without quota, leaves the count as it is. Repeating a merge counts once.
    """
    doc = storage.load_doc("failures_in_a_row")
    before = doc.get("before", {}) if doc.get("run_at") == iso(now) else doc.get("counts", {})
    counts = dict(before)
    for service in dict.fromkeys(PATIENT.values()):
        parts = [part for part, owner in PATIENT.items() if owner == service]
        if any(part in failed for part in parts):
            counts[service] = before.get(service, 0) + 1
        elif _asked(service, features) and not any(part in out_of_quota for part in parts):
            counts.pop(service, None)
    storage.save_doc("failures_in_a_row", {"run_at": iso(now), "before": before, "counts": counts})
    once = {part: counts[PATIENT[part]] for part in failed if part in PATIENT and counts[PATIENT[part]] < RUNS_IN_A_ROW}
    return [part for part in failed if part not in once], once


def report_parts(failed, out_of_quota, once=None):
    """Say on the page of the run which parts failed. That page is public, so it holds their names and counts only.

    The step itself succeeds, so that the final page is published. The last step of the job reads `failed` and fails the run.
    `once` has the parts that failed but do not fail the run yet.
    """
    names = lambda parts: ", ".join(PARTS[name] for name in parts)  # noqa: E731

    def warn(title, text):
        _publish_summary(f"**{title}:** {text}")
        if os.environ.get("GITHUB_ACTIONS"):
            pipeline.log(f"::warning title={title}::{text}")
    if failed:
        _publish_summary(f"**These parts failed:** {names(failed)}. The log says why. Everything else is saved.")
        if path := os.environ.get("GITHUB_OUTPUT"):
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"failed={names(failed)}\n")
    if once:
        text = ", ".join(f"{PARTS[name]} (failure {count} in a row)" for name, count in once.items())
        warn("Failed, tried again next time", f"{text}. Failure {RUNS_IN_A_ROW} in a row marks the run as failed.")
    if out_of_quota:
        warn("Out of quota", f"{names(out_of_quota)}. What is left waits for a later run.")


def part_warnings(failed, out_of_quota, features, once=None):
    """The same for the message about the run, with the reasons. It is private."""
    reason = lambda name: (features.get(name) or {}).get("note") or "the log says why"  # noqa: E731
    return ([f"{PARTS[name]} failed: {reason(name)}" for name in failed]
            + [f"{PARTS[name]} failed (failure {count} in a row, the run fails from {RUNS_IN_A_ROW}): {reason(name)}" for name, count in (once or {}).items()]
            + [f"{PARTS[name]} is out of quota. What is left waits for a later run" for name in out_of_quota])


@contextmanager
def _merging(title, state_dir, dry_run):
    """The storage, settings, plan and run time for one half of a merge, while no other run writes."""
    settings, plan = load_config("settings.json"), read_state(Path(state_dir) / "plan.json.gz")
    now = pipeline.parse_time(plan["run_at"])  # one time for all stages, so "new in this run" means the same everywhere
    try:
        with timing.phase("open the database"):
            storage = _storage(dry_run)
        try:
            start = time.monotonic()
            with only_run(storage, settings["schedule"]["wait_for_other_run_minutes"], pipeline.log):
                timing.add("wait for other runs", time.monotonic() - start)
                yield storage, settings, plan, now
        finally:
            storage.close()
    finally:
        timing.report(title, pipeline.log)


def merge_page(state_dir, results_dir, dry_run=False):
    """First half: save what the shards read and build the page, so that it can go online before the slow parts.

    Jobs close here only for the reason they always do: the employer's own complete list has not had them for days. Nothing else is
    closed, no model is asked and no message is sent. Building the page only reads.
    """
    with _merging("the first half of the merge", state_dir, dry_run) as (storage, settings, plan, now):
        books = pipeline.Books(storage, now)
        books.postpone({cid: until for cid, until in plan["cooling"].items() if (books.sources.get(cid, {}).get("tried_at") or "") <= iso(now)})
        texts = dict(storage.load_doc("unread").get("texts", {}))
        board_health, rows = books.saved.get("boards", []), []
        for name, roster in plan["shards"].items():
            missing = ""
            try:
                lines = read_recording(Path(results_dir) / f"{name}.jsonl.gz", name, plan["run_at"])
            except BadFile as exc:
                lines, missing = [], str(exc)
            with timing.phase(f"save {name}", storage) as notes:
                row = merge_shard(storage, settings, now, books, name, roster, lines, texts)
                notes += [f"{row['employers']} employers", f"{row['jobs']} jobs"]
                if missing:
                    row["status"] = f"missing: {missing}"
                rows.append(row)
                for line in lines:
                    if line["kind"] == "boards":
                        try:
                            board_health = merge_boards(storage, settings, now, board_health, line)
                        except (KeyError, TypeError, ValueError, AttributeError) as exc:
                            pipeline.log(f"The results of the VC boards were not usable ({type(exc).__name__}).")
                books.save_sources(storage)
        _publish_summary(summary(rows))
        storage.save_doc("health", {**books.saved, "sources": books.sources, "features": books.features, "boards": board_health})
        (Path(state_dir) / TEXTS).write_bytes(gzip.compress(json.dumps({"version": VERSION, "run_at": plan["run_at"], "texts": texts}).encode(), 1))
        with timing.phase("build the page", storage):
            pipeline.close_by_date(storage, settings, now)
            jobs = pipeline.publish(storage, settings, now)
        pipeline.log(f"First page: {len(jobs)} open jobs. The model, the searches and the messages come next.")


def merge_rest(state_dir, use_jsearch=True, use_notify=True, use_gemini=True, force_overview=False, dry_run=False):
    """Second half: JSearch, the model, the trends, the messages and the final page.

    An outside service that fails is reported and does not stop the rest. Anything else that goes wrong, such as a lost database, is raised.
    """
    with _merging("the second half of the merge", state_dir, dry_run) as (storage, settings, plan, now):
        handed = read_state(Path(state_dir) / TEXTS)
        if handed.get("run_at") != plan["run_at"]:
            raise BadFile("the saved texts belong to another run")
        books = pipeline.Books(storage, now)  # again from the storage, because a local run may have saved something in between
        texts = {**storage.load_doc("unread").get("texts", {}), **handed["texts"]}
        with timing.phase("JSearch", storage):
            pipeline.note_jsearch(books.features, pipeline.fetch_jsearch(storage, settings, now, use_jsearch and not dry_run, texts), now)
        facts = {}
        failed, out_of_quota = pipeline.finish(storage, settings, now, books, books.saved.get("boards", []), texts, use_notify, use_gemini, force_overview=force_overview, dry_run=dry_run, facts=facts)
        failed, once = weigh_failures(storage, now, failed, out_of_quota, books.features)
        if not dry_run:
            planned = {cid for roster in plan["shards"].values() for cid in roster}
            run_summary.keep(storage, settings, now, planned, facts, part_warnings(failed, out_of_quota, facts["features"], once), pipeline.log)
    report_parts(failed, out_of_quota, once)


def merge(state_dir, results_dir, use_jsearch=True, use_notify=True, use_gemini=True, force_overview=False, dry_run=False):
    merge_page(state_dir, results_dir, dry_run)
    merge_rest(state_dir, use_jsearch, use_notify, use_gemini, force_overview, dry_run)
