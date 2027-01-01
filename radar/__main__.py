"""Command line: python -m radar run | build | check"""
import argparse
import json
import sys

from dotenv import load_dotenv

from .util import ROOT, load_config, now_utc

USAGE = {"greenhouse": "slug", "lever": "slug [eu]", "ashby": "slug", "workday": "tenant server site",
         "successfactors": "host [path]", "smartrecruiters": "slug", "eightfold": "host domain [pcsx|apply|sitemap]",
         "oracle": "host site [careers-address]", "phenom": "host slug [country/language]", "avature": "host path", "taleo": "tenant section",
         "sitemap": "host [sitemap]", "google": "google", "hackernews": "who-is-hiring", "tokyodev": "tokyodev", "bytedance": "bytedance", "shopee": "shopee", "grab": "grab",
         "careersgov": "careersgov", **dict.fromkeys(("workable", "recruitee", "teamtailor", "personio", "bamboohr", "breezy", "jazzhr", "jobvite"), "slug")}
KEYS = {"workday": ("tenant", "server", "site"), "successfactors": ("host", "path"), "eightfold": ("host", "domain", "feed"),
        "oracle": ("host", "site", "careers"), "phenom": ("host", "slug", "path"), "avature": ("host", "path"), "taleo": ("tenant", "section"), "sitemap": ("host", "sitemap")}


def check(source, parts):
    """Test a feed with one live request and print the config entry to add."""
    from .classify import track_from_title
    from .http import FetchError, Http
    from .sources import ADAPTERS, LISTED_IN_STEPS, platforms
    from .tenants import Board

    settings = load_config("settings.json")
    keys = KEYS.get(source, ("slug", "instance"))
    company = {"name": "EDIT ME", "source": source, **dict(zip(keys, parts))}
    if len(parts) < len(USAGE[source].split(" [")[0].split()):
        sys.exit(f"usage: python -m radar check {source} {USAGE[source]}")
    pages = iter([False])
    try:
        one_page = [Board(out_of_time=lambda: next(pages, True))] if source in LISTED_IN_STEPS else []
        jobs, _ = ADAPTERS[source].fetch(company, Http(settings["http"], obey_robots=True, platforms=platforms([company])), settings.get(source), *one_page)
    except FetchError as exc:
        sys.exit(f"FAILED: {exc}")
    relevant = [j for j in jobs if track_from_title(j["title"])]
    print(f"OK: {len(jobs)} jobs listed, {len(relevant)} with a relevant or generic engineering title")
    for job in relevant[:5]:
        print(f"  {job['title']} | {'; '.join(job['locations'])}")
    print("Check that these belong to the right company, then add to config/companies.json:")
    print(json.dumps(company))


def _count(text):
    number = int(text)
    if number < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return number


def main():
    if sys.argv[1:2] == ["sara"]:
        from .sara.cli import main as sara
        return sara(sys.argv[2:])
    if sys.argv[1:2] != ["scrape"]:  # that stage never needs a key
        load_dotenv(ROOT / ".env")
    from .shards import SHARDS
    parser = argparse.ArgumentParser(prog="python -m radar")
    commands = parser.add_subparsers(dest="command", required=True)
    run_cmd = commands.add_parser("run", help="fetch everything and build the site")
    run_cmd.add_argument("--only", nargs="+", metavar="ID", help="company ids, for example greenhouse-imc")
    run_cmd.add_argument("--all", action="store_true", help="fetch every company now, not only the ones that are due")
    run_cmd.add_argument("--no-jsearch", action="store_true")
    run_cmd.add_argument("--no-workday", action="store_true")
    run_cmd.add_argument("--no-notify", action="store_true")
    run_cmd.add_argument("--no-gemini", action="store_true")
    run_cmd.add_argument("--no-boards", action="store_true", help="skip the VC boards and the search for new startups")
    run_cmd.add_argument("--workday-only", action="store_true", help="only Workday, slowly. It has its own workflow")
    run_cmd.add_argument("--force-overview", action="store_true", help="write the market overview even when no job is new")
    run_cmd.add_argument("--dry-run", action="store_true", help="use temporary files in .cache/dry-run: no database, no alerts")
    prepare_cmd = commands.add_parser("prepare", help="stage 1 of the scheduled run: write what the shards need to know")
    prepare_cmd.add_argument("--state", required=True, metavar="DIR", help="folder for the snapshots")
    prepare_cmd.add_argument("--only", nargs="+", metavar="ID", help="company ids, due or not")
    prepare_cmd.add_argument("--all", action="store_true", help="every company, not only the ones that are due")
    scrape_cmd = commands.add_parser("scrape", help="stage 2: read one shard, without the database and without any key")
    scrape_cmd.add_argument("shard", choices=SHARDS)
    scrape_cmd.add_argument("--state", required=True, metavar="DIR", help="folder with the snapshots")
    scrape_cmd.add_argument("--results", required=True, metavar="DIR", help="folder for the recording")
    scrape_cmd.add_argument("--minutes", type=_count, metavar="N", help="start no new company after N minutes")
    scrape_cmd.add_argument("--limit", type=_count, metavar="N", help="only the first N companies, without the VC boards")
    merge_cmd = commands.add_parser("merge", help="stage 3: save the recordings, send the alerts and build the site")
    merge_cmd.add_argument("--state", required=True, metavar="DIR")
    merge_cmd.add_argument("--results", metavar="DIR", help="folder with the recordings. Not needed for --part rest")
    merge_cmd.add_argument("--part", choices=("page", "rest"), help="only the first half, which saves and builds the page, or only the second. Default: both")
    for name in ("jsearch", "notify", "gemini"):
        merge_cmd.add_argument(f"--no-{name}", action="store_true")
    merge_cmd.add_argument("--force-overview", action="store_true", help="write the market overview even when no job is new")
    for stage in (prepare_cmd, merge_cmd):
        stage.add_argument("--dry-run", action="store_true", help="use temporary files in .cache/dry-run: no database, no alerts")
    local_cmd = commands.add_parser("workday-local", help="read the Workday employers from this computer. Ctrl+C saves and stops")
    local_cmd.add_argument("--limit", type=_count, metavar="N", help="only the N employers that have waited longest")
    local_cmd.add_argument("--only", nargs="+", metavar="NAME", help="these employers now, for example sifive altera")
    local_cmd.add_argument("--no-telegram", action="store_true", help="send no messages. The next main run sends the new jobs")
    local_cmd.add_argument("--publish", action="store_true", help="then rebuild the page on GitHub. Needs the GitHub CLI")
    local_cmd.add_argument("--ignore-cooldown", action=argparse.BooleanOptionalAction, default=True, help="also ask employers that challenged an earlier run (default: yes)")
    telegram_cmd = commands.add_parser("telegram", help="check the Telegram settings without sending a message")
    telegram_cmd.add_argument("--preview", action="store_true", help="print the messages for the saved jobs, without sending them")
    commands.add_parser("summary", help="the last job of the scheduled run on GitHub: send its summary to Telegram")
    commands.add_parser("copy-to-db", help="copy the JSON files in data/ into the database, once")
    commands.add_parser("build", help="rebuild _site from saved data, no network")
    sync_vec_cmd = commands.add_parser("sync-vectors", help="delta-sync open jobs into Cloudflare Vectorize")
    sync_vec_cmd.add_argument("--limit", type=_count, metavar="N", help="embed and upsert at most N jobs in this run")
    sync_vec_cmd.add_argument("--max-neurons", type=_count, metavar="N", help="stop once estimated Neurons reach N")
    check_cmd = commands.add_parser("check", help="test a company feed before adding it")
    check_cmd.add_argument("source", choices=USAGE)
    check_cmd.add_argument("parts", nargs="+")
    commands.add_parser("sara", help="build an interview dossier for one job, on this computer only")
    args = parser.parse_args()
    if args.command == "merge" and args.part != "rest" and not args.results:
        parser.error("merge needs --results")
    if args.command == "check":
        return check(args.source, args.parts)
    if args.command == "telegram" and not args.preview:
        from .notify import telegram_check
        return print("\n".join(telegram_check(20)))
    if args.command == "summary":
        from . import summary
        from .storage import open_storage
        from .util import secret
        sys.exit(0 if summary.send(load_config("settings.json"), lambda: open_storage(None, None, create=False) if secret("DB_SERVICE_URI") else None) else 1)
    from . import local, pipeline, shards
    from .lease import Busy
    from .storage import JsonStorage, StorageError, copy_all, open_storage
    try:
        if args.command == "workday-local":
            return local.run(args.limit, args.only, not args.no_telegram, args.publish, args.ignore_cooldown)
        if args.command == "run":
            return pipeline.run(args.only, not args.no_jsearch, not args.no_notify, not args.no_gemini, not args.no_workday, args.all,
                                args.workday_only, not args.no_boards, args.force_overview, args.dry_run)
        if args.command == "prepare":
            return shards.prepare(args.state, args.only, args.all, args.dry_run)
        if args.command == "scrape":
            return shards.scrape(args.shard, args.state, args.results, args.minutes, args.limit)
        if args.command == "merge" and args.part == "page":
            return shards.merge_page(args.state, args.results, args.dry_run)
        if args.command == "merge" and args.part == "rest":
            return shards.merge_rest(args.state, not args.no_jsearch, not args.no_notify, not args.no_gemini, args.force_overview, args.dry_run)
        if args.command == "merge":
            return shards.merge(args.state, args.results, not args.no_jsearch, not args.no_notify, not args.no_gemini, args.force_overview, args.dry_run)
        storage = open_storage(pipeline.DATA, pipeline.CACHE)
        if args.command == "telegram":
            from .notify import preview
            settings, now = load_config("settings.json"), now_utc()
            return print("\n".join(preview(pipeline.open_jobs(storage, settings, now), settings, storage, now)))
        if args.command == "build":
            jobs = pipeline.publish(storage, load_config("settings.json"), now_utc())
            return print(f"Built _site with {len(jobs)} jobs")
        if args.command == "sync-vectors":
            from . import vectors
            jobs = pipeline.open_jobs(storage, load_config("settings.json"), now_utc())
            kwargs = {}
            if args.limit is not None:
                kwargs["max_upserts"] = args.limit
            if args.max_neurons is not None:
                kwargs["max_neurons"] = min(args.max_neurons, vectors.MAX_NEURONS_PER_RUN)
            result = vectors.sync_vectors(storage, jobs, **kwargs)
            return print(f"Vector sync ({result['status']}): {result['note']}")
        if storage.name != "Postgres":
            sys.exit("Set DB_SERVICE_URI first.")
        if storage.company_ids():
            sys.exit("The database already has data, so nothing was copied.")
        companies, jobs, days = copy_all(JsonStorage(pipeline.DATA, pipeline.CACHE), storage)
        print(f"Copied {jobs} jobs from {companies} sources and {days} daily snapshots.")
    except (StorageError, Busy, shards.BadFile) as exc:
        sys.exit(f"Stopped: {exc}")
    except KeyboardInterrupt:
        print("\nStopped at once. Every company that was finished is saved.", file=sys.stderr)
        sys.exit(130)


if __name__ == "__main__":
    main()
