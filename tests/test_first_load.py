"""Adding many large sources at once: what is stored, what is read first, and what is sent."""
import json
from datetime import timedelta

import pytest

from radar import alerts, enrich, pipeline
from radar.sources.listing import Listing
from radar.storage import JsonStorage
from radar.util import iso, load_config
from tests.test_gaps import start, telegram, times  # noqa: F401
from tests.test_pipeline import GOOD, NOW, SETTINGS, days_later, published, raw, world  # noqa: F401

NEW = {"name": "New", "source": "greenhouse", "slug": "new"}


def day(ago):
    return (NOW - timedelta(days=ago)).date().isoformat()


@pytest.fixture
def add_source(world, monkeypatch):  # noqa: F811
    """A radar that has run before, then gets a new source with the given jobs."""
    feed, root = world
    pipeline.run()

    def add(jobs):
        feed["new"] = jobs
        real = pipeline.load_config
        monkeypatch.setattr(pipeline, "load_config", lambda name: {"companies": [GOOD, NEW]} if name == "companies.json" else real(name))
        days_later(monkeypatch, 1)
        pipeline.run()
        return feed, root
    return add


def test_a_new_source_sends_only_recent_jobs_and_one_message_about_the_rest(add_source, monkeypatch, telegram):  # noqa: F811
    sent, _ = telegram
    jobs = [raw(f"old{n}", posted_at=day(30)) for n in range(300)] + [raw("undated", posted_at=None), raw("recent", posted_at=day(2))]
    feed, root = add_source(jobs)
    assert len(published(root)) == 303  # all of them are on the page
    assert times(sent, "recent") == 1 and sum(times(sent, f"old{n}") for n in range(300)) == times(sent, "undated") == 0
    assert sum("301 older jobs for you from 1 newly added employer" in text for text in sent) == 1
    assert len(sent) <= SETTINGS["telegram"]["messages_per_run"] + 2
    feed["new"] = [*jobs, raw("late", posted_at=day(30)), raw("late-undated", posted_at=None)]
    days_later(monkeypatch, 2)
    pipeline.run()
    for name in ("late", "late-undated"):  # new in the list, so it is news whatever its date says. One of them is the top pick
        assert any(f'href="https://x.example/{name}"' in text for text in sent)
    assert times(sent, "recent") == 1 and times(sent, "old1") == 0 and sum("newly added" in text for text in sent) == 1


class Site:
    """Lists titles without text. Texts are read a few per run."""
    text = {}

    @staticmethod
    def fetch(company, http, config=None):
        return Listing([{**raw(k, title=title, description=None, path=k), "posted_at": None} for k, title in Site.titles.items()], True)

    @staticmethod
    def describe(company, http, path):
        return {"title": Site.titles[path], "locations": [], "posted_at": day(40), "description": Site.text.get(path, "VHDL and FPGA design. " * 20), "open": True}


class Http:
    def stopped(self, url):
        return False


def read(storage, now=NOW, limit=1):
    company = {"name": "Big", "source": "phenom", "host": "x", "slug": "big"}
    pipeline.update_company(storage, company, Http(), {**SETTINGS, "max_new_descriptions_per_company": limit}, now, float("inf"))
    return pipeline.CompanyStore(storage, pipeline.company_id(company))


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "ADAPTERS", {"phenom": Site})
    monkeypatch.setattr(pipeline, "company_id", lambda company: "phenom-big")
    return JsonStorage(tmp_path / "data", tmp_path / "cache")


def test_postings_whose_text_comes_later_still_belong_to_the_first_load(site):
    Site.titles, Site.text = {"1": "FPGA Engineer", "2": "Engineer", "3": "Engineer"}, {}
    store = read(site)
    assert set(store.jobs) == {"1"} and store.first_load["waiting"] == ["2", "3"]
    Site.titles = {**Site.titles, "4": "RTL Engineer"}
    store = read(site, NOW + timedelta(days=1), 9)
    assert {k for k, j in store.jobs.items() if alerts.quiet(j, 7)} == {"1", "2", "3"}
    assert "first_load" not in store.jobs["4"] and store.first_load == {}


def test_the_text_of_an_irrelevant_posting_is_never_saved(site):
    Site.titles, Site.text = {"1": "Engineer", "2": "Engineer", "3": "Accountant"}, {"2": "Plan the catering of our offices. " * 20}
    store = read(site, limit=9)
    assert set(store.jobs) == {"1"} and "2" in store.skipped
    assert set(site.load_descriptions("phenom-big")) == {"1"}


def test_the_model_reads_the_newest_matching_postings_first():
    def job(name, **kw):
        return {"id": name, "track": "Software", "level": "Entry", "min_years": 1, "region": "Other", "posted_at": day(5), "first_seen": iso(NOW), **kw}
    jobs = [job("other track", track="Other Relevant", posted_at=day(0)), job("too senior", level="Senior", posted_at=day(0)), job("too many years", min_years=8, posted_at=day(0)),
            job("undated old", posted_at=None, first_load=iso(NOW)), job("old", posted_at=day(90), region="APAC"), job("new", track="FPGA/RTL", posted_at=day(1)),
            job("undated new", posted_at=None), job("same day, nearer", region="APAC"), job("same day")]
    order = [j["id"] for j in sorted(jobs, key=lambda j: enrich.order(j, SETTINGS))]
    assert order[:6] == ["undated new", "new", "same day, nearer", "same day", "old", "undated old"]
    assert set(order[6:]) == {"other track", "too senior", "too many years"}


def test_a_retired_feed_stays_away_even_when_it_is_found_again(tmp_path):
    storage = JsonStorage(tmp_path / "data", tmp_path / "cache")
    found = {"name": "Whatnot", "source": "ashby", "slug": "whatnot", "checked": iso(NOW)}
    storage.save_doc("startup_feeds", {"feeds": {"whatnot.com": found, "moved.example": {**found, "source": "greenhouse"}}})
    ids = {pipeline.company_id(x) for x in pipeline.employers(storage)}
    assert not ids & set(load_config("startups.json")["retired"]) and "greenhouse-whatnot" in ids  # a new address is welcome
    assert not {x for x in ids if x.startswith("workday-qualcomm")} and "eightfold-qualcomm.com" in ids
