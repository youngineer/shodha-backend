"""Reads the Workday employers from this computer, by hand, whenever it suits. Stops cleanly and continues next time."""
import re
import shutil
import signal
import subprocess
import sys
import time
from contextlib import closing, contextmanager
from datetime import timedelta
from urllib.parse import urlsplit

from . import curl, pipeline
from .http import Http
from .lease import only_run
from .llm import Gemini, LlmError
from .sources import api_url, company_id
from .storage import StorageError, open_storage
from .tenants import Tenants
from .util import ROOT, load_config, now_utc, redact

VPN_HINT = "Hint: an active VPN exit node may be triggering Cloudflare. Retry without the VPN or on another exit. If no VPN is on, wait a few hours."
MAIN_RUN_HOURS, MAIN_RUN_MINUTE = 6, 17  # the schedule in .github/workflows/radar.yml, in UTC
LEASE_CHECK_SECONDS = 60


class Session:
    """Why the run should end, asked before every request. Ctrl+C only sets a mark here, so no write is cut in half."""

    def __init__(self, needed_elsewhere=lambda: False, clock=time.monotonic, sleep=time.sleep, tick=lambda: None):
        self.reason = ""
        self._needed, self._clock, self._sleep, self.tick = needed_elsewhere, clock, sleep, tick
        self._next_check = clock() + LEASE_CHECK_SECONDS

    def interrupt(self, *_):
        if self.reason:
            raise KeyboardInterrupt
        self.reason = "keyboard"

    def halted(self):
        if not self.reason and self._clock() >= self._next_check:
            self._next_check = self._clock() + LEASE_CHECK_SECONDS
            try:
                if self._needed():
                    self.reason = self.reason or "needed"
            except StorageError:  # the next save reports it
                pass
        return bool(self.reason)

    def nap(self, seconds):
        end = self._clock() + seconds
        while not self.reason and (left := end - self._clock()) > 0:
            self.tick()
            self._sleep(min(left, 0.2))

    def nap_for_model(self, seconds):
        self.nap(seconds)
        if self.reason:
            raise LlmError("stopped", limited=True)

    @contextmanager
    def listening(self):
        before = signal.signal(signal.SIGINT, self.interrupt)
        try:
            yield
        finally:
            signal.signal(signal.SIGINT, before)


class Screen:
    """One line per company. In a terminal the line of the current one counts the seconds."""

    def __init__(self, total, width, out=None):
        self.total, self.width, self.out = total, width, out or sys.stdout
        self.live, self.shown, self.head, self.started = self.out.isatty(), -1, "", 0

    def begin(self, number, name):
        self.head, self.started, self.shown = f"[{number:>{len(str(self.total))}}/{self.total}] {name:<{self.width}}", time.monotonic(), -1
        self.tick()

    def tick(self):
        seconds = int(time.monotonic() - self.started)
        if self.live and self.head and seconds != self.shown:
            self.shown = seconds
            self.out.write(f"\r\033[K{self.head}  reading, {seconds}s")
            self.out.flush()

    def end(self, label, entry):
        found = f"{entry['open_jobs']:>4} jobs {entry.get('new_jobs') or 0:>4} new" if entry.get("open_jobs") is not None else " " * 18
        clear = "\r\033[K" if self.live else ""
        note = "" if label in ("ok", "challenged") else redact(entry.get("note") or "")[:90]
        self.say(f"{clear}{self.head}  {found}  {label:<10} {round(entry['seconds'])}s  {note}".rstrip())
        self.head = ""

    def say(self, text):
        print(redact(text), file=self.out, flush=True)


def _squash(text):
    return re.sub(r"[^a-z0-9]", "", text.lower())


def pick(names, companies):
    """The Workday employers with these names, tenants or ids. Stops with an explanation when one is unknown."""
    workday, chosen = [x for x in companies if x["source"] == "workday"], []
    for name in names:
        key = _squash(name)
        found = [x for x in workday if key and key in (_squash(x["name"]), _squash(x["tenant"]), _squash(company_id(x)))]
        found = found or [x for x in workday if key and key in _squash(x["name"])]
        if not found:
            other = next((x for x in companies if key and key == _squash(x["name"])), None)
            sys.exit(f"{other['name']} is read from {urlsplit(api_url(other)).hostname} by the main run, not from Workday." if other else
                     f"No Workday employer is called {name}. The names are in config/companies.json.")
        chosen += [x for x in found if x not in chosen]
    return chosen


def next_main_run(now):
    """When the scheduled run on GitHub starts next."""
    start = now.replace(minute=MAIN_RUN_MINUTE, second=0, microsecond=0)
    while start <= now or start.hour % MAIN_RUN_HOURS:
        start += timedelta(hours=1)
    return start


def publish_page(which=shutil.which, call=subprocess.run):
    """Start the workflow that rebuilds the page. Returns a line about how it went."""
    if not which("gh"):
        return "The page was not rebuilt, because the GitHub CLI is not installed (https://cli.github.com)."
    try:
        done = call(["gh", "workflow", "run", "publish.yml"], cwd=ROOT, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"The page was not rebuilt ({type(exc).__name__})."
    if done.returncode:
        return f"The page was not rebuilt. gh says: {redact(' '.join(done.stderr.split()))[:200]}"
    return "The page is being rebuilt on GitHub and shows these jobs in a few minutes."


def read(storage, companies, settings, now, saved, sources, session, screen, tenants, texts):
    """Read the companies one after the other and save each one. Returns [(label, entry)]."""
    rules, results, refused = settings["workday"]["local_run"], [], set()
    config = {**settings["http"], "delay_seconds": rules["delay_seconds"], "jitter": rules["jitter"],
              "tenants_before_pause": {"default": rules["challenged_in_a_row"]}}
    http = Http(config, sleep=session.nap, obey_robots=True, on_challenge=tenants.challenged, robots=tenants.robots(), halted=session.halted)
    with closing(http):
        for number, company in enumerate(companies, 1):
            if session.halted():
                break
            cid, address = company_id(company), api_url(company)
            previous = sources.get(cid, {})
            screen.begin(number, company["name"])
            _, entry = pipeline._run_company(storage, company, http, settings, now, float("inf"), sources, texts)
            challenged = http.stopped(address)
            if session.reason and not challenged:  # it keeps its place at the front of the queue
                entry.update({k: previous.get(k) for k in ("last_success", "tried_at", "checked_at")})
                entry["status"] = "partial" if entry["status"] == "ok" else entry["status"]
            pipeline.remember(tenants, http, company, entry)
            sources[cid] = entry
            storage.save_doc("health", {**saved, "sources": sources})
            label = "challenged" if challenged and entry["status"] != "ok" else "stopped" if session.reason else {"deferred": "waiting"}.get(entry["status"], entry["status"])
            screen.end(label, entry)
            results.append((label, entry))
            refused = refused | {urlsplit(address).hostname} if challenged else set()
            if len(refused) >= rules["challenged_in_a_row"]:
                session.reason = session.reason or "challenges"
    return results


def announce(storage, settings, now, texts, session, notify, screen):
    """Let the model read the new postings, then send the messages. The main run does the rest: overview, trends and page."""
    timeout = (settings["http"]["timeout_connect"], 120)
    gemini = Gemini(settings["gemini"], storage, timeout, sleep=session.nap_for_model)
    jobs = pipeline.open_jobs(storage, settings, now)
    if gemini.key and any(j["id"] in texts for j in jobs):
        screen.say("Reading the new postings with Gemini. Ctrl+C skips the rest.")
        entry, saved_readings = pipeline.read_with_model(storage, gemini, jobs, texts, settings, now)
        screen.say(f"Gemini: {entry['note']}.")
        if saved_readings:
            jobs = pipeline.open_jobs(storage, settings, now)
    if notify and not session.reason:
        first_run = not storage.load_doc("state").get("first_run_at")
        entry, _ = pipeline._tell(storage, jobs, None, settings, first_run, timeout, now)
        screen.say(f"Telegram: {entry['note']}.")
    else:
        screen.say("Telegram: nothing sent. The next main run sends the new jobs.")


def summary(results, total, reason):
    count = lambda label: sum(x == label for x, _ in results)  # noqa: E731
    parts = [f"{count(label)} {label}" for label in ("ok", "partial", "challenged", "failed", "waiting", "stopped") if count(label)]
    new = sum(entry.get("new_jobs") or 0 for _, entry in results)
    why = {"keyboard": "Stopped with Ctrl+C. ", "needed": "Stopped, because a scheduled run on GitHub needs the database. ",
           "challenges": "Stopped after several challenges in a row. "}.get(reason, "Done. ")
    lines = [f"{why}{len(results)} of {total} {'company' if total == 1 else 'companies'} visited" + (f": {', '.join(parts)}" if parts else "") + f". {new} new job{'s' if new != 1 else ''} saved."]
    left = total - len(results) + count("stopped")
    if left:
        lines.append(f"{left} left. Run the same command {'in about an hour ' if reason == 'needed' else ''}to continue.")
    return lines


def run(limit=None, only=None, notify=True, publish=False, ignore_cooldown=True, storage=None):
    settings = load_config("settings.json")
    chosen = pick(only, load_config("companies.json")["companies"]) if only else None
    storage = storage or open_storage(pipeline.DATA, pipeline.CACHE)
    try:
        if storage.name != "Postgres":
            sys.exit("Set DB_SERVICE_URI in .env first. The page is built from that database.")
        with only_run(storage, settings["workday"]["local_run"]["wait_for_other_run_minutes"], lambda text: print(text, flush=True), gives_way=True) as needed:
            session = Session(needed)
            with session.listening(), pipeline.quiet():
                _run(storage, settings, chosen, limit, notify, ignore_cooldown, session)
    finally:
        storage.close()
    if publish and session.reason != "needed":
        print(publish_page())
    else:
        start = next_main_run(now_utc()).astimezone()
        print(f"The page shows new jobs after the next main run on GitHub. It is due at {start:%H:%M on %A}, and GitHub often starts it late.")


def _run(storage, settings, chosen, limit, notify, ignore_cooldown, session):
    now = now_utc()
    settings["schedule"] = {**settings["schedule"], **settings["workday"]["own_schedule"]}
    saved = storage.load_doc("health")
    sources = saved.get("sources", {})
    tenants = Tenants(storage, settings["workday"])
    companies = chosen or [x for x in pipeline.employers(storage) if x["source"] == "workday"]
    due, waiting = pipeline.workday_due(companies, settings, now, sources, tenants, everything=bool(chosen), ignore_cooldown=ignore_cooldown)
    due = due[:limit]
    screen = Screen(len(due), max((len(x["name"]) for x in due), default=0))
    session.tick = screen.tick
    if waiting:
        screen.say(f"Left out because of a cooldown: {len(waiting)}.")
    if not due:
        return screen.say("Nothing is due. Every other Workday company was checked in the last hours. Use --only NAME to read one again.")
    screen.say(f"Reading {len(due)} of {len(companies)} Workday companies. Ctrl+C saves and stops.")
    if curl.problem():
        screen.say(curl.problem())
    texts = {}
    results = read(storage, due, settings, now, saved, sources, session, screen, tenants, texts)
    print()
    for line in summary(results, len(due), session.reason):
        screen.say(line)
    if session.reason == "challenges":
        screen.say(VPN_HINT)
    if session.reason in ("keyboard", "needed"):
        return screen.say("No messages were sent. The next main run sends the new jobs.")
    session.reason = ""  # Ctrl+C while the messages go out is a first one again
    announce(storage, settings, now, texts, session, notify, screen)
