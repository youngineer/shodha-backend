"""The three stages must leave the same data behind as one normal run, whatever breaks on the way, and tell the public nothing."""
import copy
import gzip
import json
import os
import re
import subprocess
import uuid
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path

import psycopg
import pytest

from radar import __main__ as main_module
from radar import notify, pipeline, shards, summary as run_summary
from radar.http import Http
from radar.sources import ADAPTERS, api_url, company_id, eightfold
from radar.sources.listing import Listing
from radar.storage import JsonStorage, PostgresStorage, StorageError
from radar.tenants import Tenants
from radar.util import SECRET_NAMES, iso, load_config, save_json
from tests.test_eightfold import COMPANIES as EIGHTFOLD, WAF, Reply, Site
from tests.test_gaps import telegram  # noqa: F401
from tests.test_pipeline import BAD, GOOD, NOW, raw

REAL = load_config("settings.json")
STEPS = {"name": "Steps", "source": "phenom", "host": "steps.example", "slug": "steps"}
WORKDAY = {"name": "Slow", "source": "workday", "tenant": "slow", "server": "wd1", "site": "jobs", "group": "chips"}
EVERYONE = [GOOD, BAD, STEPS, *EIGHTFOLD[:2], WORKDAY]
RUN_FILE = Path(__file__).parent.parent / ".github" / "workflows" / "radar.yml"


# The partition

class NoDocs:
    load_doc = staticmethod(lambda name: {})


def test_every_employer_is_in_exactly_one_shard_and_workday_in_none():
    everyone = pipeline.employers(NoDocs)
    placed = [company_id(x) for companies in shards.partition(everyone).values() for x in companies]
    assert len(everyone) > 1700 and len(placed) == len(set(placed))
    assert set(placed) == {company_id(x) for x in everyone if x["source"] != "workday"}


def test_eightfold_is_alone_in_one_shard_and_no_platform_is_split():
    found = shards.partition(pipeline.employers(NoDocs))
    assert {x["source"] for x in found["eightfold"]} == {"eightfold"}
    hosts = {name: {api_url(x).split("/")[2] for x in companies} for name, companies in found.items()}
    for name, others in hosts.items():
        assert name == "eightfold" or not any("eightfold" in h for h in others)
        assert not any(others & more for other, more in hosts.items() if other != name)
    listed = [source for sources in shards.SHARDS.values() for source in sources]
    assert sorted(listed) == sorted(set(ADAPTERS) - {"workday"})  # a new platform has to be given a shard
    with pytest.raises(ValueError, match="Eightfold"):
        shards.partition([{"name": "Leak", "source": "sitemap", "host": "leak.eightfold.ai"}])


# One simulated world, read in both ways

class Steps:
    """Lists titles only, like most sites of large employers."""
    titles, gone, asked, complete = {}, set(), [], True

    @classmethod
    def fetch(cls, company, http, config=None):
        return Listing([{**raw(k, title=t, description=None, path=k), "posted_at": (NOW - timedelta(days=9)).date().isoformat()} for k, t in cls.titles.items()], cls.complete)

    @classmethod
    def describe(cls, company, http, path):
        cls.asked.append(path)
        if path in cls.gone:
            raise shards.FetchError("gone", 404)
        text = "Plan the catering of our offices. " * 20 if cls.titles.get(path) == "Engineer" and path.startswith("x") else "VHDL and FPGA design. " * 20
        return {"title": cls.titles.get(path, ""), "locations": ["Tokyo, Japan"], "posted_at": None, "description": text, "open": path not in cls.gone}


class Lab:
    """Two copies of the radar with the same past: one uses `run`, the other the stages."""

    def __init__(self, root, monkeypatch):
        self.root, self.patch, self.feed, self.day = root, monkeypatch, {"good": [raw()]}, 0
        self.eightfold = {}
        self.settings = copy.deepcopy(REAL)
        self.settings["http"].update(delay_seconds={"eightfold": 0, "default": 0}, rest_between_employers={}, jitter=0, challenge_wait_seconds=0)
        self.settings["max_new_descriptions_per_company"] = 3
        self.storage = lambda: JsonStorage(root / "stages" / "data", root / "stages" / "cache")
        self.companies = EVERYONE
        lab = self

        class Board:
            @staticmethod
            def fetch(company, http, config=None):
                if company["slug"] not in lab.feed:
                    raise RuntimeError("feed changed shape")
                return lab.feed[company["slug"]], True
        (root / "site").mkdir()
        (root / "site" / "index.html").write_text("x")
        names = {"startups.json": {"companies": [], "checked_hosts": []}, "vc_boards.json": {"boards": []}}
        config = lambda name: {"companies": lab.companies} if name == "companies.json" else names.get(name) or copy.deepcopy(lab.settings)  # noqa: E731
        clock = lambda: NOW + timedelta(days=lab.day)  # noqa: E731
        for module in (pipeline, shards):
            monkeypatch.setattr(module, "load_config", config)
            monkeypatch.setattr(module, "now_utc", clock)
        monkeypatch.setattr(pipeline, "ADAPTERS", {"greenhouse": Board, "phenom": Steps, "eightfold": eightfold, "workday": ADAPTERS["workday"]})
        monkeypatch.setattr(pipeline, "SITE_SRC", root / "site")
        monkeypatch.setattr(Tenants.__init__, "__defaults__", (clock, lambda message: None))
        monkeypatch.setattr(shards, "_storage", lambda dry_run: lab.storage())
        for name in SECRET_NAMES:
            monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
        monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
        Steps.titles, Steps.gone, Steps.asked, Steps.complete = {str(n): "FPGA Engineer" for n in range(5)} | {"x1": "Engineer", "z": "Accountant"}, set(), [], True

    def use(self, side):
        base = self.root / side
        for name, path in (("DATA", base / "data"), ("CACHE", base / "cache"), ("SITE_OUT", base / "_site")):
            self.patch.setattr(pipeline, name, path)

    def sites(self):
        """Fresh Eightfold sites with the same answers for both sides."""
        site = Site(**{"jobs": 40, **self.eightfold})
        self.patch.setattr(Http, "_session", lambda http, host=None: site)
        Steps.asked = []
        return site

    def plain(self):
        self.use("plain")
        site = self.sites()
        pipeline.run(use_workday=False)
        return sorted(site.asked), sorted(Steps.asked)

    def prepare(self):
        self.use("stages")
        self.state, self.results = self.root / f"state{self.day}", self.root / f"results{self.day}"
        shards.prepare(self.state)

    def scrape(self, *names, **kw):
        site = self.sites()
        for name in names or shards.SHARDS:
            shards.scrape(name, self.state, self.results, **kw)
        return sorted(site.asked), sorted(Steps.asked)

    def merge(self, **kw):
        self.use("stages")
        shards.merge(self.state, self.results, **kw)

    def stages(self):
        self.prepare()
        asked = self.scrape()
        self.merge()
        return asked

    def everything(self, storage):
        """All that is saved, without the clock readings that differ from run to run."""
        names = ["alerts", "state", "unread", "stale_alerts", "workday", *(f"workday_board_{company_id(x)}" for x in self.companies)]
        docs = {name: storage.load_doc(name) for name in names}
        health = storage.load_doc("health")
        for entry in health["sources"].values():
            entry.pop("seconds", None)
        health["features"].pop("database")
        ids = [cid for cid in map(company_id, self.companies) if len(storage.load_company(cid)) > 1]  # Postgres gives {"jobs": {}} for an unknown one
        return {"docs": docs, "health": health, "jobs": {cid: storage.load_company(cid) for cid in ids}, "texts": {cid: storage.load_descriptions(cid) for cid in ids},
                "snapshots": storage.load_snapshots(storage.snapshot_days()), "runs": storage.load_runs(99)}

    def pages(self):
        return [{p.name: json.loads(p.read_text()) for p in (self.root / side / "_site" / "data").rglob("*.json") if p.name != "health.json"} for side in ("plain", "stages")]

    def same(self):
        plain = JsonStorage(self.root / "plain" / "data", self.root / "plain" / "cache")
        storage = self.storage()
        assert self.everything(storage) == self.everything(plain)
        storage.close()
        assert self.pages()[0] == self.pages()[1]


@pytest.fixture
def lab(tmp_path, monkeypatch):
    return Lab(tmp_path, monkeypatch)


@pytest.fixture(params=["json", "postgres"])
def both(request, lab):
    """The lab with the stages on each storage."""
    if request.param == "postgres":
        if not (uri := os.environ.get("RADAR_TEST_DB_URI")):
            pytest.skip("RADAR_TEST_DB_URI is not set")
        schema = f"radar_test_{uuid.uuid4().hex[:10]}"

        class NoApplications(PostgresStorage):  # the other schema is not in the test database
            name, applications = "JSON files", lambda self: None
        lab.storage = lambda: NoApplications(uri, schema)
        yield lab
        with psycopg.connect(uri) as conn:
            conn.execute(f"drop schema if exists {schema} cascade")
    else:
        yield lab


def refuse_from(kind, number):
    return lambda host, k, count: Reply(405, headers=WAF) if k == kind and count >= number else None


def test_stages_and_a_normal_run_ask_and_save_the_same(both):
    """Six days with new, changed, missing and unreadable postings, a cut-off list, a challenge and its cooldown."""
    lab = both
    many = {str(n): "FPGA Engineer" for n in range(9)}
    days = [
        {},
        {"feed": {"good": [raw(), raw("2"), raw("3", title="Accountant")]}, "titles": {**many, "x1": "Engineer"}},  # texts still to fetch
        {"feed": {"good": [raw("2", title="Senior FPGA Engineer")]}, "eightfold": {"jobs": 90, "refuse": refuse_from("list", 4)}, "titles": {**many, "x1": "Engineer"}},
        {"feed": {}, "gone": {"0", "1"}, "complete": False, "titles": {"5": "FPGA Engineer", "6": "RTL Engineer"}, "eightfold": {"jobs": 90, "refuse": refuse_from("text", 3)}},
        {"feed": {"good": []}, "titles": {"5": "FPGA Engineer"}, "eightfold": {"jobs": 95}},
        {"feed": {"good": [raw("2")]}, "titles": {"5": "FPGA Engineer"}, "eightfold": {"jobs": 60}},
    ]
    seen = set()
    for lab.day, world in enumerate(days):
        lab.feed = world.get("feed", lab.feed)
        lab.eightfold = world.get("eightfold", {})
        Steps.titles, Steps.gone, Steps.complete = world.get("titles", Steps.titles), world.get("gone", set()), world.get("complete", True)
        assert lab.plain() == lab.stages(), f"day {lab.day}"
        lab.same()
        storage = lab.storage()
        seen |= {x["status"] for x in storage.load_doc("health")["sources"].values()}
        storage.close()
    assert seen == {"ok", "partial", "failed", "deferred"}


def test_a_reading_that_was_cut_off_goes_on_in_the_next_run(lab):
    cid = company_id(EIGHTFOLD[0])
    lab.companies = EIGHTFOLD[:1]
    lab.eightfold = {"jobs": 100, "refuse": refuse_from("list", 7)}
    lab.stages()
    board = lab.storage().load_doc(f"workday_board_{cid}")
    assert board["progress"]["offset"] == 60 and lab.storage().load_doc("workday")["hosts"]["jobs.aa.example"]["next_try"] == iso(NOW + timedelta(hours=4))
    assert "waf_challenge" in {x.get("result") for x in shards.read_recording(lab.results / "eightfold.jsonl.gz", "eightfold", iso(NOW))}
    lab.day, lab.eightfold = 1, {"jobs": 100}
    asked, _ = lab.stages()
    assert sum(k == "list" for _, k in asked) == 5 and len(lab.storage().load_company(cid)["jobs"]) == 100
    assert lab.storage().load_doc("workday")["hosts"]["jobs.aa.example"]["challenges"] == 0


def test_an_employer_in_a_cooldown_is_not_asked(lab):
    lab.companies = EIGHTFOLD[:1]
    lab.storage().save_doc("workday", {"hosts": {"jobs.aa.example": {"next_try": iso(NOW + timedelta(hours=2)), "challenges": 1}, "slow.wd1.myworkdayjobs.com": {"evidence": {"body": "x"}}}})
    asked, _ = lab.stages()
    entry = lab.storage().load_doc("health")["sources"][company_id(EIGHTFOLD[0])]
    assert asked == [] and entry["status"] == "deferred" and "next try after" in entry["note"]
    assert "slow.wd1.myworkdayjobs.com" in lab.storage().load_doc("workday")["hosts"]


def test_saved_texts_are_not_asked_for_again_and_missing_ones_come_first(lab):
    lab.companies = [STEPS]
    lab.stages()
    first = set(Steps.asked)
    lab.day = 1
    lab.stages()
    assert len(first) == 3 and first.isdisjoint(Steps.asked) and len(first | set(Steps.asked)) == 6


# What goes wrong between the stages

def missing_days(lab):
    return {j["id"]: (j["closed_at"], j["missing_days"]) for j in lab.storage().open_jobs()}


@pytest.mark.parametrize("damage", ["gone", "empty", "garbage", "other run", "other version"])
def test_a_missing_or_damaged_shard_closes_nothing_and_the_others_count(lab, damage):
    lab.stages()
    before = missing_days(lab)
    for lab.day in range(1, 6):  # longer than it takes to close a missing job
        lab.feed["good"] = [raw(f"new{lab.day}")]
        Steps.titles = {**Steps.titles, f"n{lab.day}": "RTL Engineer"}
        lab.prepare()
        lab.scrape()
        path = lab.results / "greenhouse.jsonl.gz"
        if damage == "gone":
            path.unlink()
        elif damage in ("empty", "garbage"):
            path.write_bytes(b"" if damage == "empty" else b"\x1f\x8b not gzip" * 9)
        else:
            first = {"kind": "start", "version": 0 if damage == "other version" else shards.VERSION, "shard": "greenhouse", "run_at": "2020-01-01T00:00:00Z"}
            path.write_bytes(gzip.compress((json.dumps(first) + "\n").encode()) + path.read_bytes())
        lab.merge()
    after = missing_days(lab)
    assert after["greenhouse-good:1"] == before["greenhouse-good:1"] == (None, [])
    assert not any("greenhouse-good:new" in x for x in after) and "phenom-steps:n5" in after
    entry = lab.storage().load_doc("health")["sources"]["greenhouse-good"]
    assert entry["status"] == "deferred" and entry["last_success"] == iso(NOW) and entry["checked_at"] == iso(NOW) and entry["open_jobs"] == 1


def test_with_no_shard_at_all_the_saved_jobs_are_still_published(lab):
    lab.stages()
    lab.day = 1
    lab.prepare()
    lab.merge()
    assert "greenhouse-good:1" in (lab.root / "stages" / "_site" / "data" / "jobs-0.json").read_text()


def test_a_shard_that_stops_halfway_keeps_the_finished_employers(lab):
    lab.companies = EIGHTFOLD[:2]

    def stop(host, kind, count):
        if host == "jobs.bb.example" and kind == "list":
            raise KeyboardInterrupt
    lab.eightfold = {"refuse": stop}
    lab.prepare()
    with pytest.raises(KeyboardInterrupt):
        lab.scrape("eightfold")
    path = lab.results / "eightfold.jsonl.gz"
    path.write_bytes(path.read_bytes() + b"\x1f\x8b\x08half a line")
    lab.merge()
    sources = lab.storage().load_doc("health")["sources"]
    assert sources["eightfold-aa.example"]["status"] == "ok" and sources["eightfold-aa.example"]["open_jobs"] == 40
    assert sources["eightfold-bb.example"]["status"] == "deferred" and "did not finish" in sources["eightfold-bb.example"]["note"]


def test_a_shard_that_stops_inside_a_long_list_keeps_the_pages_it_read(lab):
    lab.companies = EIGHTFOLD[:1]

    def stop(host, kind, count):
        if kind == "list" and count == 25:
            raise KeyboardInterrupt
    lab.eightfold = {"jobs": 300, "refuse": stop}
    lab.prepare()
    with pytest.raises(KeyboardInterrupt):
        lab.scrape("eightfold")
    lab.merge()
    assert lab.storage().load_doc("workday_board_eightfold-aa.example")["progress"]["offset"] == 200
    lab.day, lab.eightfold = 1, {"jobs": 300}
    asked, _ = lab.stages()
    assert sum(k == "list" for _, k in asked) == 11 and len(lab.storage().load_company("eightfold-aa.example")["jobs"]) == 300


def test_odd_postings_do_not_cost_the_employer_its_results(lab):
    """A saved job without a text whose new title is ruled out, and a title cut in the middle of an emoji."""
    lab.companies = [GOOD, STEPS]
    lab.feed["good"] = [raw(description="")]
    assert lab.plain() == lab.stages()
    lab.same()
    lab.day, lab.feed["good"] = 1, [raw(title="Accountant", description=""), raw("2"), raw("3", title="Accountant \ud83d")]
    assert lab.plain() == lab.stages()
    lab.same()
    assert list(lab.storage().load_company("greenhouse-good")["jobs"]) == ["2"]


class Refusing(JsonStorage):
    """A database that does not take the jobs of one company. Like Postgres, it then drops everything saved with them."""
    cid = ""

    @contextmanager
    def together(self):
        self.held = []
        try:
            yield
            held, self.held = self.held, None
            for save in held:
                save()
        finally:
            self.held = None

    def _later(self, save):
        self.held.append(save) if getattr(self, "held", None) is not None else save()

    def save_doc(self, name, value):
        value = copy.deepcopy(value)
        self._later(lambda: JsonStorage.save_doc(self, name, value))

    def save_company(self, cid, value):
        def save():
            if cid == self.cid:
                raise StorageError("The database refused a request (DataError).")
            JsonStorage.save_company(self, cid, value)
        self._later(save)


def test_a_cooldown_is_kept_when_the_jobs_cannot_be_saved(lab):
    lab.companies = EIGHTFOLD[:1]
    lab.eightfold = {"refuse": refuse_from("text", 3)}
    real = lab.storage
    lab.storage = lambda: Refusing(lab.root / "stages" / "data", lab.root / "stages" / "cache")
    Refusing.cid = "eightfold-aa.example"
    lab.stages()
    assert real().load_doc("health")["sources"]["eightfold-aa.example"]["status"] == "failed"
    assert real().load_doc("workday")["hosts"]["jobs.aa.example"]["next_try"] == iso(NOW + timedelta(hours=4))


def test_a_board_that_cannot_be_saved_does_not_stop_the_merge(lab, monkeypatch):
    board, config = {"investor": "a16z", "kind": "a16z", "url": "https://b.example", "page": "https://b.example/jobs", "blocked": ""}, shards.load_config
    for module in (pipeline, shards):
        monkeypatch.setattr(module, "load_config", lambda name: {"boards": [board]} if name == "vc_boards.json" else config(name))
    monkeypatch.setattr(shards.a16z, "fetch", lambda *a: ([{**raw("b1", company="Acme", description=None), "board_company": "acme"}], {"acme"}, 5, "read 1"))
    lab.storage = lambda: Refusing(lab.root / "stages" / "data", lab.root / "stages" / "cache")
    Refusing.cid = "a16z"
    lab.stages()
    entry, = lab.storage().load_doc("health")["boards"]
    assert entry["status"] == "failed" and entry["last_success"] is None and lab.storage().load_doc("boards") == {}
    assert "greenhouse-good:1" in (lab.root / "stages" / "_site" / "data" / "jobs-0.json").read_text()


def test_the_time_budget_ends_a_shard_cleanly(lab):
    lab.prepare()
    lab.settings["http"]["time_budget_minutes"] = -1
    asked = lab.scrape("eightfold")
    lab.merge()
    assert asked == ([], [])
    entry = lab.storage().load_doc("health")["sources"]["eightfold-aa.example"]
    assert entry["status"] == "deferred" and "time budget" in entry["note"] and not entry.get("checked_at")


def test_no_request_is_sent_after_the_grace_period(lab, monkeypatch):
    """A company that is being read when the time is up saves the pages it has."""
    lab.companies = EIGHTFOLD[:1]
    clock = {"t": 0}

    def tick(host, kind, count):
        clock["t"] += 60
    lab.eightfold = {"jobs": 300, "refuse": tick}
    lab.prepare()
    monkeypatch.setattr(pipeline.time, "monotonic", lambda: clock["t"])
    monkeypatch.setattr(pipeline.Board, "__init__", lambda self, *a, out_of_time=None, _real=pipeline.Board.__init__, **kw: _real(self, *a, **kw))  # as if the adapter never looked at the time
    asked, _ = lab.scrape("eightfold", minutes=5)
    assert 5 <= len(asked) <= 11
    lab.merge()
    assert lab.storage().load_doc("workday_board_eightfold-aa.example")["progress"]["offset"] >= 40


def test_an_answer_older_than_another_run_is_not_used(lab):
    lab.stages()
    lab.day = 1
    lab.prepare()
    lab.feed["good"] = []
    lab.scrape()
    health = lab.storage().load_doc("health")
    health["sources"]["greenhouse-good"]["tried_at"] = iso(NOW + timedelta(days=1, minutes=5))
    lab.storage().save_doc("health", health)
    lab.merge()
    assert lab.storage().load_doc("health")["sources"]["greenhouse-good"] == {**health["sources"]["greenhouse-good"], "stale": False}


def test_what_a_local_workday_run_saves_in_between_is_kept(lab):
    lab.prepare()
    lab.scrape()
    cid, storage = company_id(WORKDAY), lab.storage()
    entry = {"name": "Slow", "source": "workday", "status": "ok", "tried_at": iso(NOW), "last_success": iso(NOW), "open_jobs": 1}
    storage.save_doc("health", {"sources": {cid: entry}})
    storage.save_doc("workday", {"hosts": {"slow.wd1.myworkdayjobs.com": {"challenges": 2}}})
    record = pipeline.build_record(raw("w"), "Slow", "workday", cid, None, REAL, NOW)
    storage.save_company(cid, {"jobs": {"w": record}, "skipped": [], "skipped_version": 1})
    lab.merge()
    assert lab.storage().load_doc("health")["sources"][cid]["last_success"] == iso(NOW)
    assert lab.storage().load_doc("workday")["hosts"]["slow.wd1.myworkdayjobs.com"] == {"challenges": 2}
    assert f"{cid}:w" in (lab.root / "stages" / "_site" / "data" / "jobs-0.json").read_text()


def test_merging_twice_changes_nothing(lab):
    lab.stages()
    before = lab.everything(lab.storage())
    lab.merge()
    after = lab.everything(lab.storage())
    assert after["jobs"] == before["jobs"] and after["docs"] == before["docs"]


def test_a_posting_the_database_refuses_costs_only_its_own_employer():
    if not (uri := os.environ.get("RADAR_TEST_DB_URI")):
        pytest.skip("RADAR_TEST_DB_URI is not set")
    schema = f"radar_test_{uuid.uuid4().hex[:10]}"
    storage = PostgresStorage(uri, schema)
    try:
        books = type("Books", (), {"known": [GOOD, {**GOOD, "name": "Next", "slug": "next"}], "sources": {}})()
        tape = lambda text: {"kind": "company", "result": "ok", "seconds": 1, "tape": {"texts": {}, "list": {  # noqa: E731
            "jobs": [raw(url=f"https://x.example/{text}")], "complete": True, "reported": None, "recent_only": None, "note": None, "partial": None}}}
        lines = [{**tape("a\x00b"), "id": "greenhouse-good"}, {**tape("fine"), "id": "greenhouse-next"}, {"kind": "end", "seconds": 2}]
        row = shards.merge_shard(storage, REAL, NOW, books, "greenhouse", ["greenhouse-good", "greenhouse-next"], lines, {})
        assert row["results"] == {"failed": 1, "ok": 1}
        assert storage.load_company("greenhouse-good") == {"jobs": {}} and list(storage.load_company("greenhouse-next")["jobs"]) == ["1"]
    finally:
        storage._run(lambda cur: cur.execute(f"drop schema {schema} cascade"))
        storage.close()


# Boards

def test_vc_boards_are_read_by_a_shard_and_saved_by_merge(lab, monkeypatch):
    board = {"investor": "a16z", "kind": "a16z", "url": "https://b.example", "page": "https://b.example/jobs", "blocked": ""}
    config = shards.load_config
    for module in (pipeline, shards):
        monkeypatch.setattr(module, "load_config", lambda name: {"boards": [board]} if name == "vc_boards.json" else config(name))
    turns = []

    def fetch(board, http, config, known, turn):
        turns.append((turn, known("Good"), known("Acme")))
        return [{**raw("b1", company="Acme", description=None), "board_company": "acme", "company_url": "https://acme.example"}], {"acme"}, turn + 5, "read 1"
    monkeypatch.setattr(shards.a16z, "fetch", fetch)
    monkeypatch.setattr(pipeline, "find_feeds", lambda companies, settings: [{"source": "greenhouse", "slug": "acme"} for _ in companies])
    lab.stages()
    assert lab.storage().load_doc("health")["boards"][0]["open_jobs"] == 1 and list(lab.storage().load_company("a16z")["jobs"]) == ["b1"]
    lab.day = 1
    lab.feed["acme"] = [raw("own")]
    lab.stages()  # the board linked to the employer, so its own feed is found
    assert lab.storage().load_doc("startup_feeds")["feeds"]["acme.example"]["slug"] == "acme"
    lab.day = 2
    lab.stages()
    assert turns == [(0, True, False), (5, True, False), (10, True, True)] and lab.storage().load_company("greenhouse-acme")["jobs"]


# Privacy

def walk(value, path=()):
    if isinstance(value, dict):
        for key, inner in value.items():
            yield key
            yield from walk(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from walk(inner)


def test_the_files_between_the_stages_hold_no_secret_and_no_private_field(lab, monkeypatch):
    lab.stages()
    storage = lab.storage()
    saved = storage.load_company("greenhouse-good")
    saved["jobs"]["1"]["ai"] = {"key": "k", "fit": "Strong", "fit_reason": "PRIVATE-REASON", "summary": "PRIVATE-SUMMARY"}
    saved["jobs"]["1"].update(fit="Strong", fit_reason="PRIVATE-REASON", excerpt="PRIVATE-EXCERPT")
    storage.save_company("greenhouse-good", saved)
    storage.save_doc("applications", {"note": "PRIVATE-APPLICATION"})
    storage.save_doc("telegram", {"note": "PRIVATE-PICK"})
    for name in SECRET_NAMES:
        monkeypatch.setenv(name, f"SECRET-{name}-value" if name != "DB_SERVICE_URI" else "postgresql://radar:SECRET-pw@SECRET-host.example/db")
    lab.day = 1
    lab.prepare()
    for name in SECRET_NAMES:
        monkeypatch.delenv(name)
    lab.scrape()
    files = [*lab.state.glob("*"), *lab.results.glob("*")]
    assert len(files) == 2 * len(shards.SHARDS) + 1
    for path in files:
        text = gzip.decompress(path.read_bytes()).decode()
        assert "SECRET" not in text and "PRIVATE" not in text
        keys = {key for line in text.splitlines() for key in walk(json.loads(line))}
        assert not keys & {"ai", "fit", "fit_reason", "summary", "excerpt", "evidence", "applications", "seen", "for_me", "score"}
    for path in lab.state.glob("*.json.gz"):
        state = shards.read_state(path)
        for company in state.get("saved", {}).values():
            assert set(company) <= set(shards.COMPANY_FIELDS) and all(set(j) <= set(shards.JOB_FIELDS) for j in company["jobs"].values())


@pytest.mark.parametrize("leak", ["s3cret-pa/ss", "s3cret-pa%2Fss", "db-host.example", "123:telegram-token"])
def test_a_file_with_a_secret_is_never_written(tmp_path, monkeypatch, leak):
    monkeypatch.setenv("DB_SERVICE_URI", "postgresql://radar:s3cret-pa%2Fss@db-host.example/db")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:telegram-token")
    with pytest.raises(shards.BadFile) as err:
        shards.write_state(tmp_path / "x.json.gz", {"note": f"so {leak} got here"})
    assert leak not in str(err.value) and not list(tmp_path.iterdir())


def test_scraping_uses_no_database_no_model_and_no_messages(lab, monkeypatch):
    lab.prepare()
    for name in SECRET_NAMES:
        monkeypatch.setenv(name, "postgresql://u:nothing@nowhere.example/db" if name == "DB_SERVICE_URI" else "unusable-value")

    def never(*a, **kw):
        raise AssertionError("not in this stage")
    monkeypatch.setattr(psycopg, "connect", never)
    monkeypatch.setattr(shards, "open_storage", never)
    monkeypatch.setattr(pipeline, "Gemini", never)
    monkeypatch.setattr(notify, "_send", never)
    monkeypatch.setattr(pipeline, "fetch_jsearch", never)
    lab.scrape()
    assert not (lab.root / "stages" / "data").exists()


# What only merge may do

def test_merge_sends_the_alerts_once_and_keeps_a_first_load_quiet(lab, telegram):  # noqa: F811
    sent, _ = telegram
    lab.companies = [GOOD]
    lab.stages()
    assert sent == []  # the very first run
    lab.companies, lab.day = [GOOD, {**GOOD, "name": "New", "slug": "new"}], 1
    lab.feed["new"] = [raw(f"old{n}") for n in range(30)] + [raw("fresh", posted_at=NOW.date().isoformat())]
    lab.stages()
    assert sum("https://x.example/fresh" in x for x in sent) >= 1 and not any('x.example/old1"' in x for x in sent)
    assert sum("30 older jobs for you from 1 newly added employer" in x for x in sent) == 1
    count = len(sent)
    lab.merge()  # a repeated attempt
    assert sum("newly added employer" in x for x in sent) == 1
    assert not any('x.example/fresh"' in x and "Top of your list" not in x and "to apply to next" not in x and "without an application" not in x for x in sent[count:])


def test_the_first_half_closes_nothing_by_itself_asks_no_service_and_sends_nothing(lab, monkeypatch):
    lab.stages()
    storage = lab.storage()
    old = (NOW - timedelta(days=90)).date().isoformat()
    jobs = {"jobs": {"a": {**storage.load_company("greenhouse-good")["jobs"]["1"], "id": "jsearch:a", "source": "jsearch", "last_seen": old}}}
    storage.save_company("jsearch", jobs)  # due to be closed, which only the second half may do
    health = storage.load_doc("health")
    health["features"]["jsearch"] = {"status": "ok", "last_success": iso(NOW)}
    storage.save_doc("health", health)
    lab.day = 1
    lab.prepare()
    lab.scrape("greenhouse")  # the other shards are missing

    def never(*a, **kw):
        raise AssertionError("not in the first half")
    with monkeypatch.context() as patch:
        for owner, name in ((notify, "_send"), (notify, "telegram"), (pipeline, "_tell"), (pipeline, "Gemini"), (pipeline, "fetch_jsearch"), (pipeline, "close_unseen"),
                            (pipeline.vectors, "sync_vectors"), (pipeline.alerts, "warn_stale"), (pipeline.alerts, "tell_first_load")):
            patch.setattr(owner, name, never)
        build = pipeline.publish

        def read_only(storage, *a, **kw):  # building the page writes nothing at all
            for name in [x for x in dir(storage) if x.startswith("save_")]:
                setattr(storage, name, never)
            return build(storage, *a, **kw)
        patch.setattr(pipeline, "publish", read_only)
        shards.merge_page(lab.state, lab.results)
    still = lambda cid: [j for j in lab.storage().load_company(cid)["jobs"].values() if not j.get("closed_at")]  # noqa: E731
    assert len(still("jsearch")) == 1 and still(company_id(STEPS)) and still("greenhouse-good")
    assert "greenhouse-good:1" in (lab.root / "stages" / "_site" / "data" / "jobs-0.json").read_text()
    shards.merge_rest(lab.state)
    assert still("jsearch") == []


PARTS = ["jsearch", "enrichment", "gemini", "telegram", "vectors"]


@pytest.fixture
def half(lab, monkeypatch, tmp_path, capsys):
    """A run on GitHub after its first page. Call it with results of parts, or errors they raise, to run the second half."""
    lab.companies = [GOOD]
    lab.stages()
    lab.day, lab.feed["good"] = 1, [raw(), raw("2")]
    lab.prepare()
    lab.scrape()
    shards.merge_page(lab.state, lab.results)
    page = lab.root / "stages" / "_site" / "data" / "jobs-index.json"
    page.unlink()
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-123")
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    for name in ("GITHUB_STEP_SUMMARY", "GITHUB_OUTPUT"):
        (tmp_path / name).write_text("")
        monkeypatch.setenv(name, str(tmp_path / name))
    capsys.readouterr()

    def run(**results):
        def part(name, shape):
            def call(*a, **kw):
                result = results.get(name, {"status": "ok", "note": ""})
                if isinstance(result, Exception):
                    raise result
                return shape(dict(result))
            return call
        monkeypatch.setattr(pipeline, "fetch_jsearch", part("jsearch", lambda x: x))
        monkeypatch.setattr(pipeline, "read_with_model", part("enrichment", lambda x: (x, False)))
        monkeypatch.setattr(pipeline.trends, "write_overview", part("gemini", lambda x: ({}, x)))
        monkeypatch.setattr(pipeline, "_tell", part("telegram", lambda x: (x, [])))
        monkeypatch.setattr(pipeline.vectors, "sync_vectors", part("vectors", lambda x: x))
        shards.merge_rest(lab.state)
        return (tmp_path / "GITHUB_OUTPUT").read_text(), [x for x in capsys.readouterr().out.splitlines() if x.startswith("::warning ")]
    run.page, run.summary = page, tmp_path / "GITHUB_STEP_SUMMARY"
    return run


def finished(lab):
    storage = lab.storage()
    return storage.load_doc("state")["last_run_at"] == iso(NOW + timedelta(days=1)) and len(storage.load_company("greenhouse-good")["jobs"]) == 2


ALWAYS = ["telegram", "applications"]  # a failure here fails the run at once


@pytest.mark.parametrize("part", [*PARTS, "applications"])
def test_a_part_that_fails_is_named_and_the_final_page_is_still_built(lab, half, monkeypatch, part):
    if part == "applications":
        monkeypatch.setattr(JsonStorage, "applications", lambda self: 1 / 0)
    output, warnings = half(**{part: {"status": "failed", "note": "HTTP 500"}})
    assert half.page.exists() and finished(lab)
    if part in ALWAYS:
        assert output == f"failed={shards.PARTS[part]}\n" and not warnings
        assert f"**These parts failed:** {shards.PARTS[part]}." in half.summary.read_text()
    else:
        assert output == "" and "These parts failed" not in half.summary.read_text()
        assert warnings == [f"::warning title=Failed, tried again next time::{shards.PARTS[part]} (failure 1 in a row). Failure 3 in a row marks the run as failed."]
        assert warnings[0].split("::")[-1] in half.summary.read_text()


@pytest.mark.parametrize("part", PARTS[1:])
def test_an_error_nobody_expected_in_a_part_costs_that_part_only(lab, half, part):
    output, warnings = half(**{part: TypeError("odd answer")})
    assert (output == f"failed={shards.PARTS[part]}\n") is (part in ALWAYS) and bool(warnings) is (part not in ALWAYS)
    assert half.page.exists() and finished(lab)
    health = lab.storage().load_doc("health")["features"]
    assert health[part] == {**health[part], "status": "failed", "note": "TypeError"}


def failures(lab, **counts):
    lab.storage().save_doc("failures_in_a_row", {"run_at": iso(NOW - timedelta(hours=6)), "before": {}, "counts": counts})


@pytest.mark.parametrize("part", [x for x in PARTS if x not in ALWAYS])
def test_the_third_failure_in_a_row_fails_the_run(lab, half, part):
    failures(lab, **{shards.PATIENT[part]: 2})
    output, warnings = half(**{part: {"status": "failed", "note": "HTTP 500"}})
    assert output == f"failed={shards.PARTS[part]}\n" and not warnings and half.page.exists() and finished(lab)


def test_all_parts_that_fail_are_named_on_one_line(lab, half):
    failures(lab, jsearch=2, gemini=2, vectors=2)
    output, _ = half(**dict.fromkeys(PARTS, {"status": "failed", "note": "HTTP 500"}))
    assert output == f"failed={', '.join(shards.PARTS[x] for x in PARTS)}\n" and half.page.exists()


FINE = {"jsearch": {"status": "ok", "ran": True}, "gemini": {"status": "ok", "requests": 2}, "vectors": {"status": "ok", "upserted": 1}}


@pytest.fixture
def weigh(tmp_path):
    """Call it once a run, in order. Returns the parts that fail the run and those that only warn."""
    storage, runs = JsonStorage(tmp_path / "data", tmp_path / "texts"), iter(range(1000))

    def call(failed=(), quota=(), features=FINE, at=None):
        return shards.weigh_failures(storage, NOW + timedelta(hours=6 * (next(runs) if at is None else at)), list(failed), list(quota), features)
    return call


@pytest.mark.parametrize("part", [x for x in PARTS if x not in ALWAYS])
def test_failures_are_counted_until_an_answer_comes(weigh, part):
    assert [weigh([part]) for _ in range(4)] == [([], {part: 1}), ([], {part: 2}), ([part], {}), ([part], {})]
    assert weigh() == ([], {})
    assert weigh([part]) == ([], {part: 1})


def test_both_uses_of_gemini_count_as_one_service(weigh):
    assert weigh(["enrichment"]) == ([], {"enrichment": 1})
    assert weigh(["enrichment", "gemini"]) == ([], {"enrichment": 2, "gemini": 2})
    assert weigh(["gemini"]) == (["gemini"], {})


def test_different_services_do_not_add_up(weigh):
    assert [weigh([x]) for x in ("jsearch", "gemini", "vectors")] == [([], {"jsearch": 1}), ([], {"gemini": 1}), ([], {"vectors": 1})]


@pytest.mark.parametrize("idle", [{}, {"jsearch": {"status": "ok", "ran": False}, "gemini": {"status": "ok"}, "vectors": {"status": "ok", "upserted": 0, "deleted": 0}},
                                  dict.fromkeys(FINE, {"status": "skipped"})])
def test_a_run_that_asked_nothing_neither_adds_nor_clears(weigh, idle):
    """JSearch is asked once a day, so without this three bad days would never count as three in a row."""
    parts = ["jsearch", "gemini", "vectors"]
    for _ in range(2):
        assert weigh(parts)[0] == []
        assert weigh(features=idle) == ([], {})
    assert weigh(parts) == (parts, {})


def test_running_out_of_quota_neither_adds_nor_clears(weigh):
    weigh(["gemini"]), weigh(["gemini"])
    assert weigh(quota=["enrichment", "gemini"]) == ([], {})
    assert weigh(["gemini"]) == (["gemini"], {})


def test_a_repeated_merge_counts_once(weigh):
    assert [weigh(["vectors"], at=1) for _ in range(4)] == [([], {"vectors": 1})] * 4
    assert weigh(["vectors"], at=2) == ([], {"vectors": 2})
    assert weigh(at=2) == ([], {})  # the second attempt went well
    assert weigh(["vectors"], at=3) == ([], {"vectors": 1})


@pytest.mark.parametrize("part", ALWAYS)
def test_telegram_and_applications_always_fail_the_run(weigh, part):
    assert weigh([part, "vectors"]) == ([part], {"vectors": 1})


@pytest.mark.parametrize("part", PARTS)
def test_a_database_that_fails_inside_a_part_stops_the_second_half(half, part):
    with pytest.raises(StorageError):
        half(**{part: StorageError("Lost the database connection.")})
    assert not half.page.exists()


def test_a_database_that_fails_during_jsearch_is_not_called_a_jsearch_failure(lab, monkeypatch):
    monkeypatch.setenv("RAPIDAPI_KEY", "test-key-123")

    def lost(*a, **kw):
        raise StorageError("Lost the database connection.")
    monkeypatch.setattr(pipeline.jsearch, "fetch", lost)
    with pytest.raises(StorageError):
        pipeline.fetch_jsearch(lab.storage(), lab.settings, NOW)


def test_gemini_out_of_quota_only_warns(lab, half):
    output, warnings = half(enrichment={"status": "ok", "note": "", "out_of_quota": True}, gemini={"status": "failed", "note": "", "out_of_quota": True})
    assert output == "" and half.page.exists() and finished(lab)
    assert warnings == [f"::warning title=Out of quota::{shards.PARTS['enrichment']}, {shards.PARTS['gemini']}. What is left waits for a later run."]


def test_gemini_errors_count_more_than_its_quota(half):
    output, warnings = half(enrichment={"status": "failed", "note": "", "out_of_quota": True})
    assert output == "" and len(warnings) == 1 and f"{shards.PARTS['enrichment']} (failure 1 in a row)" in warnings[0]


@pytest.mark.parametrize("status,body,failed", [(429, '{"error": {"message": "quota", "details": [{"quotaId": "GenerateRequestsPerDayPerProject"}]}}', False), (500, "", True)])
def test_what_gemini_answers_decides_between_quota_and_a_failure(lab, monkeypatch, tmp_path, capsys, status, body, failed):
    """Through the real client, with only the network replaced."""
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-123")
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "output"))
    (tmp_path / "output").write_text("")

    class Model(pipeline.Gemini):
        def __init__(self, *a, **kw):
            super().__init__(*a, post=lambda *a, **kw: type("R", (), {"status_code": status, "text": body})(), sleep=lambda s: None, clock=iter(range(0, 10**6, 100)).__next__)
    monkeypatch.setattr(pipeline, "Gemini", Model)
    lab.companies = [GOOD]
    failures(lab, gemini=2)
    lab.stages()
    both = f"{shards.PARTS['enrichment']}, {shards.PARTS['gemini']}"
    assert (tmp_path / "output").read_text() == (f"failed={both}\n" if failed else "")
    assert (f"::warning title=Out of quota::{both}." in capsys.readouterr().out) is not failed


def test_nothing_is_reported_when_nothing_failed(half):
    assert half() == ("", []) and "failed:" not in half.summary.read_text() and "quota" not in half.summary.read_text()


def test_a_warning_about_quiet_sources_that_does_not_arrive_is_a_telegram_failure(lab, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:abc")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")
    monkeypatch.setattr(notify, "telegram", lambda *a, **kw: {"status": "ok", "note": "no new matching jobs"})
    stale = {"x": {"name": "X", "source": "greenhouse"}}
    for problem, status in (("HTTP 500", "failed"), ("", "ok")):
        monkeypatch.setattr(notify, "send_text", lambda text, settings, _problem=problem: _problem)
        entry, _ = pipeline._tell(lab.storage(), [], stale, lab.settings, False, (1, 1), NOW)
        assert entry["status"] == status


@pytest.mark.parametrize("error", [StorageError("Lost the database connection."), RuntimeError("a bug")])
@pytest.mark.parametrize("step", ["save_snapshot", "save_run", "publish"])
def test_any_other_error_in_the_second_half_fails_the_run(lab, monkeypatch, step, error):
    lab.stages()
    lab.day = 1
    lab.prepare()
    lab.scrape()
    shards.merge_page(lab.state, lab.results)

    def broken(*a, **kw):
        raise error
    monkeypatch.setattr(pipeline if step == "publish" else JsonStorage, step, broken)
    monkeypatch.setattr(main_module, "load_dotenv", lambda *a: None)
    monkeypatch.setattr("sys.argv", ["radar", "merge", "--part", "rest", "--state", str(lab.state)])
    with pytest.raises((SystemExit, RuntimeError)) as stopped:
        main_module.main()
    assert str(error) in str(stopped.value)  # SystemExit with a text, or the error itself: both end with exit code 1


def test_a_local_run_between_the_halves_is_kept(lab):
    lab.stages()
    lab.day = 1
    lab.prepare()
    lab.scrape()
    shards.merge_page(lab.state, lab.results)
    storage, cid = lab.storage(), company_id(WORKDAY)
    health = storage.load_doc("health")
    health["sources"][cid] = {**health["sources"][cid], "status": "ok", "note": "read at home"}
    storage.save_doc("health", health)
    shards.merge_rest(lab.state)
    assert lab.storage().load_doc("health")["sources"][cid]["note"] == "read at home"


def test_the_second_half_needs_the_first(lab):
    lab.prepare()
    with pytest.raises(shards.BadFile):
        shards.merge_rest(lab.state)


def test_the_times_are_reported_without_secrets(lab, monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary.md"))
    monkeypatch.setenv("LOGIN_PASSWORD", "a-long-password")
    monkeypatch.setattr(pipeline, "save_json", lambda path, *a, **kw: None if path.name == "last_run.json" else save_json(path, *a, **kw))
    lab.stages()
    notices = [x for x in capsys.readouterr().out.splitlines() if x.startswith("::notice title=")]
    first, second = ("".join(x for x in notices if f"the {half} half" in x) for half in ("first", "second"))
    assert all(f"save {name} " in first for name in shards.SHARDS) and "Gemini" in second and "vectors" in second and "build the page" in second
    assert all(len(x) < 300 for x in notices) and len(notices) <= 10  # longer lines are cut, and GitHub shows ten for a step
    assert all("," not in x.split("::")[1] for x in notices) and "a-long-password" not in "".join(notices)
    assert "### Time of the second half of the merge" in (tmp_path / "summary.md").read_text()


def test_merge_counts_gemini_requests_once_and_stops_at_the_limit(lab, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-123")
    calls = []

    class Model(pipeline.Gemini):
        def __init__(self, *a, **kw):
            super().__init__(*a, post=lambda url, json=None, **kw: calls.append(json) or type("R", (), {"status_code": 500, "text": ""})(), sleep=lambda s: None, clock=lambda: len(calls) * 100.0, today=lambda: "2026-12-24")
    monkeypatch.setattr(pipeline, "Gemini", Model)
    lab.settings["gemini"]["jobs"].update(requests_per_day=4)
    lab.companies = [GOOD]
    lab.storage().save_doc("llm_usage", {"2026-12-24": {REAL["gemini"]["jobs"]["model"]: 2}})
    lab.stages()
    assert lab.storage().load_doc("health")["features"]["gemini"]["status"] == "failed"  # the overview got no answer either
    usage = lab.storage().load_doc("llm_usage")["2026-12-24"]
    assert usage[REAL["gemini"]["jobs"]["model"]] == 4 and "FPGA Engineer" in json.dumps(calls[0])


def test_merge_shards_jobs_under_the_chunk_limit_without_dropping_any(lab, monkeypatch):
    lab.feed["good"] = [raw(str(n)) for n in range(30)]
    monkeypatch.setattr(pipeline.chunk_jobs, "__defaults__", (3_000,))
    lab.stages()
    data = lab.root / "stages" / "_site" / "data"
    manifest = json.loads((data / "jobs-index.json").read_text())
    assert manifest["left_out"] == 0 and manifest["total"] >= 30 and len(manifest["chunks"]) > 1
    rows = [j for c in manifest["chunks"] for j in json.loads((data / c["file"]).read_text())["jobs"]]
    assert len(rows) == manifest["total"] and all(len(c["hash"]) == 12 for c in manifest["chunks"])


def test_the_summary_names_every_shard_and_its_problems(lab, monkeypatch, tmp_path):
    lab.eightfold = {"refuse": refuse_from("list", 1)}
    lab.prepare()
    lab.scrape("greenhouse", "eightfold")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary.md"))
    monkeypatch.setenv("LOGIN_PASSWORD", "a-long-password")
    lab.merge()
    text = (tmp_path / "summary.md").read_text()
    assert all(f"| {name} |" in text for name in shards.SHARDS)
    assert re.search(r"\| greenhouse \| ok \| 0m \d\ds \| 2 \| 1 ok, 1 failed \| 1 \| 1 \|", text) and "2 waf_challenge" in text and "| successfactors | missing" in text
    assert "a-long-password" not in text and "Bad, failed. RuntimeError while reading the feed" in text


# The workflow

def job(name):
    text = RUN_FILE.read_text()
    return re.search(rf"^  {name}:\n(.*?)(?=^  \w+:\n|\Z)", text, re.S | re.M)[1]


def test_only_prepare_merge_and_tell_see_secrets():
    text = RUN_FILE.read_text()
    assert not re.search(r"secrets|github\.token|GITHUB_TOKEN", job("scrape")) and "inherit" not in text
    assert set(re.findall(r"secrets\.(\w+)", job("prepare"))) == {"DB_SERVICE_URI"}
    assert set(re.findall(r"secrets\.(\w+)", text.split("jobs:")[0])) == set()
    assert set(re.findall(r"secrets\.(\w+)", job("tell"))) == {"DB_SERVICE_URI", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"}
    assert "contents: write" in job("merge") and ": write" not in job("tell") and ": write" not in re.sub("#.*", "", job("scrape") + job("prepare"))


def steps(name):
    return re.split(r"^      - ", job(name), flags=re.M)[1:]


def test_the_first_page_is_online_before_the_slow_half_and_survives_it():
    order = ["--part page", "name: Publish the first page", "--part rest", "git push", "name: Publish the final page"]
    found = [next(i for i, step in enumerate(steps("merge")) if text in step) for text in order]
    assert found == sorted(found)
    save, first, rest, _, final = (steps("merge")[i] for i in found)
    assert set(re.findall(r"secrets\.(\w+)", save)) == {"DB_SERVICE_URI"}  # cannot reach the model, the searches or Telegram
    assert "steps.save.outcome == 'success'" in rest and "steps.rest.outcome == 'success'" in final
    assert "continue-on-error" not in save + first + rest + final + steps("merge")[-1]


def merge_steps(**results):
    """Which steps of the merge job run, by the conditions in the workflow. results: outcome by step id, `failed` is the output."""
    values = {"steps.save.outcome": "success", "steps.rest.outcome": "success", "steps.rest.outputs.failed": "", **{f"steps.{k.replace('__', '.')}": v for k, v in results.items()}}
    ran, healthy = [], True
    for step in steps("merge"):
        name = re.search(r"name: (.+)", step)
        condition = re.search(r"^        if: (?:\$\{\{ )?(.+?)(?: \}\})?(?: #.*)?$", step, re.M)
        text = condition[1] if condition else "success()"
        for key, value in values.items():
            text = text.replace(key, repr(value))
        text = text.replace("&&", "and").replace("!cancelled()", "True").replace("always()", "True").replace("success()", str(healthy))
        if eval(text, {"__builtins__": {}}) and name:
            ran.append(name[1])
        if "id: save" in step and values["steps.save.outcome"] != "success" or "id: rest" in step and values["steps.rest.outcome"] != "success":
            healthy = False
    return ran


FINAL, COMMIT, MARK = "Publish the final page", "Commit data", "Fail the run if a part failed"


def test_which_steps_run_after_a_failure():
    assert merge_steps()[-2:] == [COMMIT, FINAL]  # all went well
    for part in shards.PARTS.values():
        assert merge_steps(rest__outputs__failed=part)[-3:] == [COMMIT, FINAL, MARK]
    broken = merge_steps(rest__outcome="failure")
    assert COMMIT in broken and FINAL not in broken
    unsaved = merge_steps(save__outcome="failure", rest__outcome="skipped")
    assert COMMIT in unsaved and FINAL not in unsaved and "Publish the first page" not in unsaved


def test_the_summary_comes_last_and_knows_every_step_by_name():
    tell = job("tell")
    assert "needs: [prepare, scrape, merge]" in tell and "if: ${{ !cancelled() }}" in tell and "actions: read" in tell
    assert RUN_FILE.read_text().rstrip().endswith("run: python -m radar summary") and not re.search(r"needs:.*tell", RUN_FILE.read_text())
    assert "GITHUB_OUTPUT" not in tell and "upload-artifact" not in tell
    names = [re.search(r"name: (.+)", step)[1] for step in steps("merge") if "name: " in step]
    assert all(names.count(x) == 1 for x in (run_summary.STEP_FIRST, run_summary.STEP_REST, run_summary.STEP_FINAL, run_summary.STEP_MARK))


def script(text, name):
    """The shell commands of the step with this name."""
    block = text.split(f"name: {name}\n")[1].split("run: |\n")[1]
    lines = []
    for line in block.splitlines():
        if line.strip() and not line.startswith("  " * (4 if "using: composite" in text else 5)):
            break
        lines.append(line.strip())
    return "\n".join(lines)


def shell(text, **env):
    return subprocess.run(["bash", "-e", "-o", "pipefail", "-c", text], env={"PATH": os.environ["PATH"], **env}, capture_output=True, text=True)


def test_the_last_step_fails_the_run_and_names_the_part():
    done = shell(script(RUN_FILE.read_text(), MARK), FAILED="Gemini (overview), Telegram")
    assert done.returncode == 1 and done.stdout.startswith("::error title=Parts of the run failed::Gemini (overview), Telegram.")


@pytest.mark.parametrize("answers,private", [({}, True), ({"data/jobs-0.json": "200"}, False), ({"data/applications.json": "500"}, False), ({"app.js": "503"}, True)])
def test_no_second_page_after_a_failed_privacy_check(tmp_path, answers, private):
    action = (RUN_FILE.parent.parent / "actions" / "publish" / "action.yml").read_text()
    (tmp_path / "deploy.ndjson").write_text('{"type": "deploy", "targets": ["https://page.example"]}\n')
    (tmp_path / "bin").mkdir()
    curl = tmp_path / "bin" / "curl"
    cases = "".join(f'*/{path}) printf {status} ;; ' for path, status in answers.items())
    curl.write_text(f'#!/bin/bash\ncase "${{@: -1}}" in {cases}*) printf 401 ;; esac\n')
    curl.chmod(0o755)
    env = {"RUNNER_TEMP": str(tmp_path), "PATH": f"{curl.parent}:{os.environ['PATH']}"}
    settings = {"TOKEN": "t", "ACCOUNT": "a", "PASSWORD": "a-long-password"}
    before = script(action, "Check the settings")
    assert shell(before, **env, **settings).returncode == 0
    assert (shell(script(action, "Check that it is private"), **env).returncode == 0) is private
    assert (shell(before, **env, **settings).returncode == 0) is private


def test_the_command_line_accepts_what_the_workflow_runs(monkeypatch):
    called = []
    monkeypatch.setattr(main_module, "load_dotenv", lambda *a: None)
    for name in ("prepare", "merge_page", "merge_rest"):
        monkeypatch.setattr(shards, name, lambda *a, _name=name: called.append((_name, a[0])))
    for command in re.findall(r"run: python -m radar ((?:prepare|merge) .*)", RUN_FILE.read_text()):
        monkeypatch.setattr("sys.argv", ["radar", *command.replace("$RUNNER_TEMP", "/tmp").replace('"', "").split()])
        main_module.main()
    assert called == [("prepare", "state"), ("merge_page", "/tmp/state"), ("merge_rest", "/tmp/state")]


def test_no_job_waits_for_the_tests():
    assert "pytest" in job("test") and "secrets." not in job("test") and ": write" not in job("test")
    assert not re.search(r"needs:.*test", RUN_FILE.read_text()) and "pytest" not in job("prepare")


def test_the_matrix_has_every_shard_and_enough_time_to_upload():
    rows = re.findall(r"- \{ shard: ([\w-]+), minutes: (\d+), step_minutes: (\d+), job_minutes: (\d+) \}", job("scrape"))
    assert [name for name, *_ in rows] == list(shards.SHARDS)
    for _, minutes, step, whole in rows:
        assert int(minutes) + shards.GRACE_SECONDS / 60 + 5 <= int(step) and int(step) + 5 <= int(whole)
    assert "fail-fast: false" in job("scrape") and "if: always()" in job("scrape") and "needs.prepare.result == 'success'" in job("merge") and "!cancelled()" in job("merge")
    assert re.search(r"concurrency:\n  group: job-radar\n  cancel-in-progress: false", RUN_FILE.read_text())
    assert "ubuntu-slim" not in re.sub("#.*", "", RUN_FILE.read_text())
