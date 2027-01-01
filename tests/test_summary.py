"""The summary of a run: numbers that add up, never those of another run, and nothing of it in the public log."""
import json
import os
import random
import uuid
from datetime import timedelta

import psycopg
import pytest

from radar import message, notify, shards, summary, vectors
from radar.storage import JsonStorage, PostgresStorage, StorageError
from radar.util import iso, load_config
from tests.test_pipeline import GOOD, NOW, raw
from tests.test_shards import WORKDAY, half, lab  # noqa: F401

SETTINGS = load_config("settings.json")
LATER = NOW + timedelta(days=1)


def entry(*ids, seen=NOW, company="Acme"):
    return {"id": ids[0], "also": list(ids[1:]), "first_seen": iso(seen), "company": company}


def page(jobs, at=NOW):
    return {"version": summary.VERSION, "run_at": iso(at), "entries": summary.entries(jobs)}


def adds_up(x):
    return x["before"] + x["new"] + x["reopened"] + x["split"] - x["closed"] - x["removed"] - x["joined"] == x["now"]


OLD = NOW - timedelta(days=9)


@pytest.mark.parametrize("was,now,closed,expected", [
    ([entry("a")], [entry("a"), entry("b", seen=LATER)], [], {"new": 1}),
    ([entry("a")], [entry("a"), entry("b", seen=OLD)], [], {"reopened": 1}),
    ([entry("a")], [entry("a"), entry("b", seen=NOW - timedelta(hours=2))], [], {"new": 1}),  # a local run that began before the last page and saved after it
    ([entry("a"), entry("b")], [entry("a")], ["b"], {"closed": 1}),
    ([entry("a"), entry("b")], [entry("a")], [], {"removed": 1}),
    ([entry("a", "b", "c")], [entry("a"), entry("b"), entry("c")], [], {"split": 2}),
    ([entry("a"), entry("b")], [entry("b", "a")], [], {"joined": 1}),
    ([entry("a", "b")], [entry("b")], ["a"], {}),  # one copy went, the other keeps the entry
    ([entry("a")], [entry("b", "a", seen=LATER)], [], {}),  # the employer's own listing took over from a board
    ([entry("a", "b"), entry("c")], [entry("a", "c"), entry("b")], [], {}),  # regrouped, the same number
])
def test_what_changed(was, now, closed, expected):
    found = summary.compare(page(was), now, closed)
    kinds = ("new", "reopened", "closed", "removed", "split", "joined")
    assert {k: found[k] for k in kinds if found[k]} == expected and adds_up(found)


def random_page(rng, ids):
    ids, found = rng.sample(ids, rng.randint(0, len(ids))), []
    while ids:
        size = rng.choice((1, 1, 1, 2, 3, 5))
        found.append(entry(*ids[:size], seen=NOW + timedelta(days=rng.randint(-5, 5))))
        ids = ids[size:]
    return found


def test_the_numbers_always_add_up():
    rng = random.Random(7)
    ids = [f"greenhouse-x:{n}" for n in range(25)]
    for _ in range(3000):
        was, now = random_page(rng, ids), random_page(rng, ids)
        found = summary.compare(page(was), now, rng.sample(ids, 8))
        assert adds_up(found) and min(v for v in found.values() if isinstance(v, int)) >= 0
        assert (found["before"], found["now"]) == (len(was), len(now))


def test_the_record_of_a_big_page_is_small_and_its_hashes_differ():
    jobs = [entry(f"workday-employer-{n % 400}:JR{n}") for n in range(26_000)]
    assert len(summary.entries(jobs)) < 240_000 and len({summary.short(j["id"]) for j in jobs}) == len(jobs)


def test_the_five_employers_with_the_most_new_jobs():
    jobs = [entry(f"{name}:{n}", seen=LATER, company=name) for name, count in zip("abcdefg", (1, 2, 3, 4, 5, 5, 1)) for n in range(count)]
    assert summary.compare(page([]), jobs, [])["employers"] == [("e", 5), ("f", 5), ("d", 4), ("c", 3), ("b", 2)]


@pytest.mark.parametrize("neurons,indexed,said", [(7_999, 10_000, []), (8_000, 10_000, ["Workers AI: 80%"]), (0, 10_417, ["Vectorize: 80%"]), (None, None, [])])
def test_a_free_limit_is_mentioned_from_80_percent(neurons, indexed, said):
    assert [x.split(" of the")[0] for x in summary.free_limits({"neurons_today": neurons, "indexed": indexed})] == said


def test_neurons_are_added_up_over_the_runs_of_a_day(tmp_path, monkeypatch):
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "a")
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "test-token")
    storage = JsonStorage(tmp_path / "data", tmp_path / "cache")

    def post(url, json=None, **kw):
        body = {"result": {"data": [[0.0] * vectors.DIMENSIONS for _ in json["text"]]}} if json and "text" in json else {"success": True}
        return type("R", (), {"status_code": 200, "json": lambda self: body})()
    jobs = [{"id": f"x:{n}", "title": "FPGA Engineer"} for n in range(3)]
    first = vectors.sync_vectors(storage, jobs[:1], post=post, log=lambda m: None)
    second = vectors.sync_vectors(storage, jobs, post=post, log=lambda m: None)
    assert second["neurons_today"] == pytest.approx(first["neurons"] + second["neurons"], abs=0.02) and second["neurons"] > 0
    assert vectors.sync_vectors(storage, jobs, post=post, log=lambda m: None)["neurons_today"] == second["neurons_today"]
    doc = storage.load_doc(vectors.STATE_DOC)
    storage.save_doc(vectors.STATE_DOC, {**doc, "spent": {**doc["spent"], "day": "2020-01-01"}})
    assert vectors.sync_vectors(storage, jobs, post=post, log=lambda m: None)["neurons_today"] == 0


# A whole run on GitHub

class Database(JsonStorage):
    """Stands in for Postgres, the only storage that is private."""
    name = "Postgres"


class GitHub:
    """A run on GitHub: the merge really runs, the answers of the jobs API and Telegram are made up."""

    def __init__(self, lab, monkeypatch):  # noqa: F811
        self.lab, self.patch, self.sent, self.log, self.problem = lab, monkeypatch, [], [], ""
        lab.storage = lambda: Database(lab.root / "stages" / "data", lab.root / "stages" / "cache")
        lab.companies = [GOOD, WORKDAY]
        for name, value in (("GITHUB_REPOSITORY", "me/repo"), ("GITHUB_RUN_ID", "1"), ("TELEGRAM_BOT_TOKEN", "123:abc"), ("TELEGRAM_CHAT_ID", "42")):
            monkeypatch.setenv(name, value)
        monkeypatch.setattr(shards.pipeline.notify, "telegram", lambda *a, **kw: {"status": "ok", "note": ""})
        monkeypatch.setattr(shards.pipeline.alerts, "warn_stale", lambda *a: "")
        monkeypatch.setattr(shards.pipeline.alerts, "tell_first_load", lambda *a: "")
        self.clock(0)

    def clock(self, day):
        self.lab.day = day
        self.patch.setattr(summary, "now_utc", lambda: NOW + timedelta(days=day, minutes=20))

    def at(self, minutes):
        return iso(NOW + timedelta(days=self.lab.day, minutes=minutes))

    def merge(self, run=1, day=0):
        self.clock(day)
        self.patch.setenv("GITHUB_RUN_ID", str(run))
        self.lab.stages()

    def tell(self, run=1, bad=(), results=None, open_db=None, status=200, skip=(), scrape="success"):
        """bad: steps of the merge that failed. skip: steps that did not run."""
        self.patch.setenv("GITHUB_RUN_ID", str(run))
        names = ["Save, classify and build the first page", summary.STEP_FIRST, summary.STEP_REST, "Commit data", summary.STEP_FINAL, summary.STEP_MARK]
        skip = {*skip, *(() if summary.STEP_MARK in bad else (summary.STEP_MARK,))}
        steps = [{"name": x, "conclusion": "failure" if x in bad else "skipped" if x in skip else "success", "completed_at": self.at(12 + n)} for n, x in enumerate(names)]
        listed = [{"name": "prepare", "started_at": self.at(0), "completed_at": self.at(1), "conclusion": "success", "status": "completed", "steps": []},
                  {"name": "scrape (greenhouse)", "started_at": self.at(1), "completed_at": self.at(9), "conclusion": scrape, "status": "completed", "steps": []},
                  {"name": "merge", "started_at": self.at(10), "completed_at": self.at(31), "conclusion": "failure" if bad else "success", "status": "completed", "steps": steps}]
        results = results or {"prepare": "success", "scrape": scrape, "merge": "failure" if bad else "success"}
        self.patch.setenv("NEEDS", json.dumps({k: {"result": v, "outputs": {}} for k, v in results.items()}))
        answer = type("R", (), {"status_code": status, "json": lambda self: {"jobs": listed}})()
        worked = summary.send(SETTINGS, open_db or self.lab.storage, self.log.append, lambda *a, **kw: answer, lambda s: None,
                              lambda text, settings, silent=False: self.sent.append((text, silent)) or self.problem)
        return worked, message.readable(self.sent[-1][0]) if self.sent else ""

    def total(self):
        return json.loads((self.lab.root / "stages" / "_site" / "data" / "jobs-index.json").read_text())["total"]


@pytest.fixture
def github(lab, monkeypatch):  # noqa: F811
    return GitHub(lab, monkeypatch)


def test_two_runs_give_numbers_that_match_the_page(github):
    github.lab.feed["good"] = [raw(), raw("2")]
    github.merge()
    worked, text = github.tell()
    assert worked and "Now: 2\nThere is no earlier page" in text and github.sent[-1][1]  # silent when all is well
    github.lab.feed["good"] = [raw("2"), raw("3"), raw("4")]
    github.merge(run=2, day=1)
    _, text = github.tell(run=2)
    assert f"Before: 2\nNew: +2\nReopened: +0\nClosed: -0\nNow: {github.total()}" in text and github.total() == 4
    assert "Checked 1: 1 complete, 0 failed" in text and "First page after 13 minutes\nWhole run 31 minutes" in text
    assert github.log == ["Summary sent."] * 2 and message.length(github.sent[-1][0]) < message.LIMIT


def test_the_same_through_a_real_database(github):
    if not (uri := os.environ.get("RADAR_TEST_DB_URI")):
        pytest.skip("RADAR_TEST_DB_URI is not set")
    schema = f"radar_test_{uuid.uuid4().hex[:10]}"
    PostgresStorage(uri, schema).close()

    class NoApplications(PostgresStorage):  # the other schema is not in the test database
        applications = lambda self: None  # noqa: E731
    github.lab.storage = lambda: NoApplications(uri, schema, create=False)
    try:
        github.merge()
        github.tell()
        github.lab.feed["good"] = [raw(), raw("2")]
        github.merge(run=2, day=1)
        assert "Before: 1\nNew: +1\nReopened: +0\nClosed: -0\nNow: 2" in github.tell(run=2)[1]
    finally:
        with psycopg.connect(uri) as conn:
            conn.execute(f"drop schema if exists {schema} cascade")


def test_a_run_that_failed_after_its_first_page_is_counted_by_the_next_one(github):
    github.merge()
    github.tell()
    github.lab.feed["good"] = [raw(), raw("2")]
    github.merge(run=2, day=1)
    _, text = github.tell(run=2, bad=[summary.STEP_REST], skip=[summary.STEP_FINAL])
    assert "Job Radar: failed" in text and f"Failed step: {summary.STEP_REST}" in text and "first page of this run is online" in text and "New" not in text
    assert "me/repo/actions/runs/2" in text and not github.sent[-1][1]
    github.lab.feed["good"] = [raw(), raw("2"), raw("3")]
    github.merge(run=3, day=2)
    assert "Before: 1\nNew: +2" in github.tell(run=3)[1]


def test_numbers_of_another_run_or_attempt_are_never_sent(github):
    github.merge()
    _, text = github.tell(run=2)
    assert "numbers of this run could not be read" in text and "Now:" not in text
    github.clock(1)  # the same run again a day later, whose merge saved nothing
    _, text = github.tell()
    assert "numbers of this run could not be read" in text and not github.lab.storage().load_doc(summary.PAGE)


def test_a_merge_that_is_repeated_compares_with_the_last_finished_page(github):
    github.merge()
    github.tell()
    shards.merge(github.lab.state, github.lab.results)
    _, text = github.tell()
    assert "Before: 1\nNew: +0\nReopened: +0\nClosed: -0\nNow: 1" in text


def test_a_local_run_in_between_is_counted_and_sends_nothing_itself(github, monkeypatch):
    github.merge()
    github.tell()
    before = github.lab.storage().load_doc(summary.NUMBERS)
    monkeypatch.delenv("GITHUB_RUN_ID")
    github.lab.feed["good"] = [raw(), raw("2")]
    github.lab.day = 1
    github.lab.stages()
    assert github.lab.storage().load_doc(summary.NUMBERS) == before and len(github.sent) == 1
    github.lab.feed["good"] = [raw(), raw("2"), raw("3")]
    github.merge(run=2, day=2)
    assert "Before: 1\nNew: +2" in github.tell(run=2)[1]


def test_a_dry_run_and_json_storage_keep_no_numbers(github, lab, monkeypatch):  # noqa: F811
    lab.prepare()
    lab.scrape()
    lab.merge(dry_run=True)
    assert not lab.storage().load_doc(summary.NUMBERS)
    lab.storage = lambda: JsonStorage(lab.root / "stages" / "data", lab.root / "stages" / "cache")
    lab.stages()
    assert not lab.storage().load_doc(summary.NUMBERS)


def test_numbers_that_cannot_be_saved_do_not_cost_the_page(github, monkeypatch):
    monkeypatch.setattr(summary, "collect", lambda *a: 1 / 0)
    github.merge()
    assert github.total() == 1
    assert "could not be read" in github.tell()[1]


def lost():
    raise StorageError("postgres://user:pass@host")


@pytest.mark.parametrize("how,says", [
    ({"results": {"prepare": "failure", "scrape": "skipped", "merge": "skipped"}, "status": 500}, "Failed job: prepare"),
    ({"bad": ["Save, classify and build the first page"], "skip": [summary.STEP_FIRST, summary.STEP_REST, summary.STEP_FINAL]}, "Failed step: Save, classify and build the first page\nThe page still shows the run before."),
    ({"bad": [summary.STEP_FINAL]}, "also checks that the page is private"),
    ({"open_db": lost}, "numbers of this run could not be read"),
    ({"open_db": lambda: None}, "numbers of this run could not be read"),
    ({"status": 500}, "numbers of this run could not be read"),
])
def test_a_short_message_when_there_are_no_numbers_to_send(github, how, says):
    github.merge()
    worked, text = github.tell(**how)
    assert worked and says in text and "Now:" not in text and "actions/runs/1" in text
    assert "postgres" not in " ".join(github.log)


@pytest.mark.parametrize("how", [{"open_db": lost}, {"run": 2}])
def test_a_database_that_loses_the_numbers_fails_the_run(github, monkeypatch, how):
    """Run 2 finds only the numbers of run 1, as after a merge that could not save its own."""
    monkeypatch.setenv("DB_SERVICE_URI", "postgres://set")
    github.merge()
    worked, text = github.tell(**how)
    assert not worked and "could not be read" in text and github.log[-1].startswith("The database did not")
    assert github.tell()[0] is True


def test_a_page_that_cannot_be_noted_fails_the_run(github, monkeypatch):
    monkeypatch.setenv("DB_SERVICE_URI", "postgres://set")
    github.merge()
    monkeypatch.setattr(Database, "save_doc", lambda *a: lost())
    worked, text = github.tell()
    assert not worked and "Now: 1" in text  # the message went out


def test_failures_beside_a_finished_page_are_warnings(github):
    github.merge()
    _, text = github.tell(bad=["Commit data", summary.STEP_MARK], scrape="failure")
    assert "Job Radar: finished, with failures" in text and "Now: 1" in text and not github.sent[-1][1]
    assert '- The step "Commit data" failed\n- The machine "scrape (greenhouse)" did not finish' in text and summary.STEP_MARK not in text


def test_a_summary_that_does_not_arrive_fails_its_job_and_tells_the_log_nothing(github):
    github.merge()
    github.problem = "HTTP 400. Bad Request: can't parse <b>Now: 25,000"
    assert github.tell()[0] is False and github.log == ["The summary was not sent: HTTP 400."]
    assert github.lab.storage().load_doc(summary.PAGE)["entries"]  # the page is online all the same


def test_without_telegram_nothing_is_sent(github, monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN")
    monkeypatch.delenv("TELEGRAM_CHAT_ID")
    assert github.tell() == (True, "")


def test_failed_parts_are_warnings_with_their_reason(half, lab, monkeypatch):  # noqa: F811
    monkeypatch.setenv("GITHUB_RUN_ID", "1")
    lab.storage = lambda: Database(lab.root / "stages" / "data", lab.root / "stages" / "cache")
    half(vectors={"status": "failed", "note": "HTTP 500"}, gemini={"status": "failed", "note": "", "out_of_quota": True})
    warnings = lab.storage().load_doc(summary.NUMBERS)["numbers"]["warnings"]
    assert warnings == [f"{shards.PARTS['vectors']} failed (failure 1 in a row, the run fails from 3): HTTP 500", f"{shards.PARTS['gemini']} is out of quota. What is left waits for a later run"]


def test_the_third_failure_in_a_row_is_a_plain_failure():
    features = {"vectors": {"note": "HTTP 500"}}
    assert shards.part_warnings(["vectors"], [], features, {}) == [f"{shards.PARTS['vectors']} failed: HTTP 500"]


def test_names_from_outside_are_escaped_and_long_lists_cut():
    numbers = {"jobs": {**summary.compare(page([]), [entry("a:1", seen=LATER, company="<b>A&B")], []), "since": ""}, "limits": [], "warnings": [f"w{n} <" for n in range(14)],
               "sources": {"checked": 9, "ok": 1, "partial": 0, "failed": 8, "waiting": 3, "names": [f"<{n}>" for n in range(8)]},
               "gemini": {"read": 3, "queued": 4, "left": [["reading postings", 100, 460], ["the overview", 9, 16]]}}
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("GITHUB_REPOSITORY", "me/repo")
        patch.setenv("GITHUB_RUN_ID", "1")
        text = summary.full_message(numbers, SETTINGS, None, 1900, True)
    assert "&lt;b&gt;A&amp;B: 1" in text and "&lt;4&gt; and 3 more" in text and "- and 4 more, see the run" in text
    assert "Read 3 of 4 postings" in text and "100 of 460 for reading postings, 9 of 16 for the overview" in text and "The first page was not published" in text


def test_a_silent_message_makes_no_sound(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:abc")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")
    bodies = []
    post = lambda url, timeout, json: bodies.append(json) or type("R", (), {"status_code": 200})()  # noqa: E731
    for silent in (True, False):
        assert notify.send_text("x", SETTINGS, post=post, silent=silent) == ""
    assert [x["disable_notification"] for x in bodies] == [True, False]
