"""Several feeds for one employer, boards that lead to new employers, and postings the model has not read yet."""
import json
import re
from datetime import timedelta
from pathlib import Path

import pytest

from radar import enrich, pipeline
from radar.dedupe import merge
from radar.sources import ADAPTERS, api_url, company_id
from radar.storage import JsonStorage
from radar.util import iso, load_config
from tests.test_pipeline import NOW, SETTINGS, published, raw, world  # noqa: F401
from tests.test_store_dedupe import job

WORKDAY = {"id": "workday-nvidia-site:JR2032225", "source": "workday", "company": "NVIDIA", "title": "ASIC Engineer", "url": "https://nvidia.wd5.myworkdayjobs.com/x_JR2032225"}
OWN = {"id": "eightfold-nvidia.com:893399639698", "source": "eightfold", "company": "NVIDIA", "title": "ASIC Engineer (Hardware)", "url": "https://jobs.nvidia.com/careers/job/893399639698", "req_id": "JR2032225"}


@pytest.fixture
def storage(tmp_path):
    return JsonStorage(tmp_path / "data", tmp_path / "cache")


def test_two_feeds_of_one_employer_merge_on_the_requisition_number():
    (kept,) = merge([job(**OWN, first_seen="2026-12-30T00:00:00Z"), job(**WORKDAY)])
    assert kept["id"] == WORKDAY["id"] and kept["also"] == [OWN["id"]] and kept["sources"] == ["eightfold", "workday"]


def test_a_like_title_alone_never_merges_two_feeds():
    assert len(merge([job(**OWN), job(**{**WORKDAY, "id": "workday-nvidia-site:JR2032226", "title": OWN["title"]})])) == 2


def test_a_requisition_number_counts_only_within_one_employer_and_when_it_is_long_enough():
    assert len(merge([job(**OWN), job(**{**WORKDAY, "company": "Micron"})])) == 2
    assert len(merge([job(**{**OWN, "req_id": "12"}), job(**{**WORKDAY, "id": "workday-nvidia-site:12"})])) == 2


def test_two_rows_with_one_number_in_the_same_feed_stay_apart():
    assert len(merge([job(**OWN), job(**{**OWN, "id": "eightfold-nvidia.com:2", "url": "https://jobs.nvidia.com/careers/job/2"})])) == 2


def test_two_feeds_merge_on_the_address():
    a = {**OWN, "req_id": None, "url": WORKDAY["url"] + "?source=site"}
    assert len(merge([job(**a), job(**{**WORKDAY, "id": "workday-nvidia-site:x"})])) == 1


def test_a_job_is_only_marked_unchecked_when_every_feed_with_it_is_quiet(storage, monkeypatch):
    monkeypatch.setattr(pipeline, "employers", lambda s: [{"name": "NVIDIA", "source": "workday", "tenant": "nvidia", "site": "site"},
                                                          {"name": "NVIDIA", "source": "eightfold", "host": "jobs.nvidia.com", "domain": "nvidia.com"}])
    company = {"name": "NVIDIA"}
    for cid, ext, req in (("workday-nvidia-site", "JR2032225", None), ("eightfold-nvidia.com", "8933", "JR2032225")):
        store = pipeline.CompanyStore(storage, cid)
        store.jobs[ext] = pipeline.build_record(raw(ext, url=f"https://{cid}/{ext}", req_id=req), company["name"], cid.split("-")[0], cid, None, SETTINGS, NOW)
        store.save(pipeline.c.CLASSIFIER_VERSION)
    old, fresh = {"last_success": iso(NOW - timedelta(days=5)), "name": "NVIDIA"}, {"last_success": iso(NOW), "name": "NVIDIA"}
    storage.save_doc("health", {"sources": {"workday-nvidia-site": dict(old), "eightfold-nvidia.com": dict(fresh)}})
    (one,) = pipeline.open_jobs(storage, SETTINGS, NOW)
    assert "stale_since" not in one
    storage.save_doc("health", {"sources": {"workday-nvidia-site": dict(old), "eightfold-nvidia.com": dict(old)}})
    assert pipeline.open_jobs(storage, SETTINGS, NOW)[0]["stale_since"] == old["last_success"]


def test_a_covered_workday_employer_waits_only_while_the_other_feed_works():
    company = {"name": "NVIDIA", "source": "workday", "tenant": "nvidia", "server": "wd5", "site": "s", "covered_by": "eightfold-nvidia.com"}

    class Free:
        def next_try(self, host):
            return None
    health = {company_id(company): {"last_success": iso(NOW - timedelta(days=3))}, "eightfold-nvidia.com": {"last_success": iso(NOW)}}
    assert pipeline.workday_due([company], SETTINGS, NOW, health, Free())[0] == []
    health["eightfold-nvidia.com"]["last_success"] = iso(NOW - timedelta(days=3))
    assert pipeline.workday_due([company], SETTINGS, NOW, health, Free())[0] == [company]
    health["eightfold-nvidia.com"]["last_success"] = iso(NOW)
    health[company_id(company)]["last_success"] = iso(NOW - timedelta(days=8))
    assert pipeline.workday_due([company], SETTINGS, NOW, health, Free())[0] == [company]


def test_postings_the_model_could_not_read_wait_for_the_next_run(storage):
    text = "FPGA work. " * 60
    jobs = [job(id=f"google-google:{n}", source="google", title="FPGA Engineer") for n in range(3)] + [job(id="lever-x:1", source="lever")]
    jobs[0]["ai"] = {"key": enrich.text_key("FPGA Engineer", text)}
    pipeline.keep_unread(storage, jobs, {**{j["id"]: text for j in jobs}, "google-google:9": text})
    assert set(storage.load_doc("unread")["texts"]) == {"google-google:1", "google-google:2"}
    for one in jobs:
        one["ai"] = {"key": enrich.text_key(one["title"], text)}
    pipeline.keep_unread(storage, jobs, storage.load_doc("unread")["texts"])
    assert storage.load_doc("unread")["texts"] == {}


def board_job(storage, number, company, link):
    store = pipeline.CompanyStore(storage, "hackernews-who-is-hiring")
    store.jobs[number] = pipeline.build_record(raw(number, company_url=link), company, "hackernews", "hackernews-who-is-hiring", None, SETTINGS, NOW)
    store.save(pipeline.c.CLASSIFIER_VERSION)


def test_boards_lead_to_employers_we_do_not_track(storage, monkeypatch):
    board_job(storage, "1", "Newchip", "https://jobs.ashbyhq.com/newchip/123")
    board_job(storage, "2", "Known", "https://known.example")
    board_job(storage, "3", "Sitely", "https://www.sitely.example/careers")
    board_job(storage, "4", "Agency", "https://jobs.lever.co/someoneelse")
    looked = []
    monkeypatch.setattr(pipeline, "find_feeds", lambda companies, settings: looked.extend(x["name"] for x in companies) or [
        {"source": "greenhouse", "slug": "sitely"} if x["name"] == "Sitely" else None for x in companies])
    assert pipeline.discover_employers(storage, SETTINGS, NOW, lambda name: name == "Known") == (3, 2)
    assert sorted(looked) == ["Agency", "Sitely"]
    feeds = storage.load_doc("startup_feeds")["feeds"]
    assert {x["slug"] for x in feeds.values() if x.get("slug")} == {"newchip", "sitely"}
    assert pipeline.discover_employers(storage, SETTINGS, NOW, lambda name: name == "Known") == (0, 0)  # remembered


def test_a_board_job_keeps_the_name_of_its_employer(world, monkeypatch):  # noqa: F811
    feed, root = world
    feed["good"] = [raw(company="Tiny Chips")]
    pipeline.run()
    assert next(iter(published(root).values()))["company"] == "Tiny Chips"


def test_every_configured_employer_can_be_read():
    companies = load_config("companies.json")["companies"]
    ids = [company_id(x) for x in companies]
    assert len(ids) == len(set(ids)) and all(re.fullmatch(r"[\w.\-]+", x) for x in ids)
    assert all(api_url(x).startswith("https://") and x["source"] in ADAPTERS for x in companies)
    assert {x["covered_by"] for x in companies if x.get("covered_by")} <= set(ids)
    page = Path(__file__).parent.parent.joinpath("site", "app.js").read_text()
    labels = re.search(r"SOURCE_LABEL = \{(.*?)\};", page)[1]
    assert all(re.search(rf"\b{name}:", labels) for name in ADAPTERS)


def test_texts_of_new_postings_come_before_an_old_backlog(storage, monkeypatch):
    asked = []

    class Site:
        @staticmethod
        def fetch(company, http, config=None):
            return [{**raw(str(n), description=None, path=str(n)), "posted_at": f"2026-12-{n:02}"} for n in range(1, 21)], True

        @staticmethod
        def describe(company, http, path):
            asked.append(int(path))
            return {"title": "FPGA Engineer", "locations": [], "posted_at": None, "description": "VHDL. " * 60, "open": True}

    class Http:
        def stopped(self, url):
            return False
    monkeypatch.setattr(pipeline, "ADAPTERS", {"phenom": Site})
    settings = {**SETTINGS, "max_new_descriptions_per_company": 3}
    entry = pipeline.update_company(storage, {"name": "Big", "source": "phenom", "host": "x", "slug": "big"}, Http(), settings, NOW, float("inf"))
    assert asked == [20, 19, 18] and entry["open_jobs"] == 20 and "17 descriptions still to fetch" in entry["note"]
