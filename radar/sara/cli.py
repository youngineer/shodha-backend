"""The command line of sara."""
import argparse
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from datetime import date
from pathlib import Path

from dotenv import load_dotenv

from ..llm import Gemini, LlmError
from ..storage import PostgresStorage, StorageError, open_storage
from ..util import ROOT, load_config, secret

PICKS = 12
EDITORS = {"zed": "zeditor"}  # Arch installs Zed under this name


def slug(text, limit=48):
    plain = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower().replace("+", "p").replace("#", "sharp")
    plain = re.sub(r"[^a-z0-9]+", "-", plain).strip("-")
    return (plain if len(plain) <= limit else plain[:limit + 1].rpartition("-")[0] or plain[:limit]) or "unnamed"


def target(job, out=None, today=None):
    """Where the dossier goes. Never inside this repo, because the repo is public."""
    if out:
        path = Path(out).expanduser()
        if path.is_dir():
            path = path / filename(job, today)
    else:
        path = Path(secret("SARA_OUTPUT_DIR") or "~/SARA").expanduser() / filename(job, today)
    # resolve() follows links, so a link that leads back into the repo is refused too.
    path = path.resolve()
    if path.is_relative_to(ROOT.resolve()):
        sys.exit(f"Refused: {path} is inside the public shodha repo, and a dossier holds personal data. Choose a folder outside it.")
    return path


def filename(job, today=None):
    return f"{today or date.today().isoformat()}_{slug(job['company'])}_{slug(job['title'])}.md"


def save(path, text):
    """Readable only by you, and never half written."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".sara-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def open_editor(path, launch=subprocess.Popen):
    """Start SARA_EDITOR without waiting for it. Returns a problem in words, or ""."""
    words = shlex.split(secret("SARA_EDITOR"))
    if not words:
        return ""
    found = shutil.which(words[0]) or shutil.which(EDITORS.get(words[0], ""))
    if not found:
        return f"SARA_EDITOR is {words[0]}, which is not installed."
    try:
        launch([found, *words[1:], str(path)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError as exc:
        return f"{words[0]} did not start ({type(exc).__name__})."
    return ""


def pick(found, ask=input, tty=None):
    """Let the reader choose when several jobs match."""
    if len(found) == 1:
        return found[0]
    for n, j in enumerate(found[:PICKS], 1):
        place = ", ".join(p for p in (j["city"], j["country"]) if p)
        print(f"{n:3}. {j['company']}: {j['title']}" + (f" ({place})" if place else "") + (", closed" if j["closed_at"] else ""), file=sys.stderr)
    if len(found) > PICKS:
        print(f"     and {len(found) - PICKS} more. Add a word to narrow it down.", file=sys.stderr)
    if not (sys.stdin.isatty() if tty is None else tty):
        sys.exit("Several jobs match. Run sara again with one of these ids:\n" + "\n".join(f"  sara {shlex.quote(j['id'])}" for j in found[:PICKS]))
    while True:
        try:
            answer = ask(f"Which one? 1 to {min(PICKS, len(found))}, or Enter to stop: ").strip()
        except (EOFError, KeyboardInterrupt):
            answer = ""
        if not answer:
            sys.exit("Stopped.")
        if answer.isdecimal() and 1 <= int(answer) <= min(PICKS, len(found)):
            return found[int(answer) - 1]


def arguments(argv):
    p = argparse.ArgumentParser(prog="sara", description="Build an interview dossier for one job. It stays on this computer.")
    p.add_argument("query", nargs="*", help="a job id, a job address, or words from the company and title")
    p.add_argument("--company", help="for a job shodha does not have, together with --role")
    p.add_argument("--role")
    p.add_argument("--jd-file", metavar="FILE", help="the job description. Use - for stdin")
    p.add_argument("--track", choices=("fpga", "swe", "hft"), help="instead of the detected one")
    p.add_argument("--no-news", action="store_true", help="skip the search for recent news")
    p.add_argument("--open", action=argparse.BooleanOptionalAction, default=True, help="open the result in SARA_EDITOR")
    p.add_argument("--out", metavar="PATH", help="another file or folder, outside this repo")
    args = p.parse_args(argv)
    args.query = " ".join(args.query)
    if args.query and (args.company or args.role):
        p.error("give either a job to look up, or --company and --role")
    if not args.query and not (args.company and args.role):
        p.error("name a job, or give --company and --role with --jd-file")
    return args


def description_from(args):
    """The posting given by hand, from a file or from stdin."""
    if args.jd_file and args.jd_file != "-":
        try:
            return Path(args.jd_file).expanduser().read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError) as exc:
            sys.exit(f"The job description could not be read ({type(exc).__name__}): {args.jd_file}")
    if args.jd_file == "-" or not args.query and not sys.stdin.isatty():
        if sys.stdin.isatty():
            print("Paste the job description, then press Ctrl+D.", file=sys.stderr)
        return sys.stdin.read().strip()
    return ""


def find(args, storage, apps, settings):
    """The job with its description and the application that belongs to it. Returns (job, application, note)."""
    from . import jobs, resume
    text = description_from(args)
    if not args.query:
        if not text:
            sys.exit("Give the job description with --jd-file FILE, or pipe it in.")
        job = jobs.by_hand(args.company, args.role, text)
        return job, resume.match(apps, job), ""
    found = jobs.search(storage.index(), args.query)
    if found:
        job = jobs.load(storage, pick(found)["id"])
        app = resume.match(apps, job)
        if text:
            return {**job, "description": text}, app, ""
        text, note = jobs.full_text(storage, job, app, settings)
        return {**job, "description": text}, app, note
    # setu also logs jobs that shodha never listed.
    is_url = re.match(r"https?://", args.query, re.I)
    app = resume.match(apps, {"id": "", "url": args.query, "company": "", "title": ""}) if is_url else None
    if app and (text or app["job_description"]):
        return jobs.by_hand(app["company"] or "Unknown company", app["role_title"] or "Unknown role", text or app["job_description"], args.query), app, ""
    sys.exit(f"No job matches {args.query!r}. For a job shodha does not have, use --company, --role and --jd-file.")


def build(args, storage, settings, say):
    from . import brief, jobs, news, resume
    read = storage.read if isinstance(storage, PostgresStorage) else None
    apps, apps_note = resume.applications(read)
    job, app, text_note = find(args, storage, apps, settings)
    if not job["description"]:
        sys.exit("There is no text for this job. Save the posting to a file and pass it with --jd-file.")
    path = target(job, args.out)
    track = args.track or jobs.track_of(job, app)
    say(f"{job['company']}: {job['title']} ({track})")
    bank = resume.load(read, app, track)
    contacts, contacts_note = resume.contacts(read, job["company"])
    if args.no_news:
        items = []
    else:
        say("Looking for recent news...")
        items, news_note = news.fetch(job["company"], job["title"], track, secret("TAVILY_API_KEY"))
        say(news_note)
    settings["gemini"]["sara"]["model"] = secret("SARA_MODEL") or settings["gemini"]["sara"]["model"]
    gemini = Gemini(settings["gemini"], storage, (settings["http"]["timeout_connect"], 240))
    say(f"Writing with {gemini.name('sara')}...")
    answer, model, problem = brief.ask(gemini, brief.prompt(job, bank, items, track))
    if problem:
        say(f"{problem}. {model} wrote it instead.")
    parts, dropped = brief.clean(answer, job, bank, items)
    if dropped:
        say(f"Left out {dropped} point{'s' if dropped > 1 else ''} the posting or the resume does not support.")
    if not parts["thesis"] or not parts["rounds"]:
        sys.exit(f"{model} gave no usable answer, so nothing was saved. Try again in a minute.")
    notes = [n for n in dict.fromkeys([text_note, apps_note, *bank["notes"], contacts_note]) if n]
    save(path, brief.render(job, app, bank, contacts, None if args.no_news else items, parts, track, notes, model, date.today().isoformat()))
    return path


def main(argv=None):
    if os.environ.get("GITHUB_ACTIONS") or os.environ.get("CI"):
        sys.exit("sara reads personal data, so it does not run on a CI machine.")
    args = arguments(sys.argv[1:] if argv is None else argv)
    load_dotenv(ROOT / ".env")
    from ..pipeline import CACHE, DATA
    say = lambda text: print(text, file=sys.stderr, flush=True)  # noqa: E731
    storage = None
    try:
        # A folder inside the repo is refused before any request is spent.
        target({"company": "", "title": ""}, args.out)
        storage = open_storage(DATA, CACHE, create=False)
        path = build(args, storage, load_config("settings.json"), say)
    except (StorageError, LlmError) as exc:
        sys.exit(f"Stopped: {exc}")
    except KeyboardInterrupt:
        sys.exit("Stopped.")
    finally:
        if storage:
            storage.close()
    print(path)
    if args.open and (problem := open_editor(path)):
        say(problem)
