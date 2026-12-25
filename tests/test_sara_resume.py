import re
from datetime import datetime, timezone

import psycopg
import pytest

from radar.sara import resume
from radar.storage import StorageError


def day(n):
    return datetime(2026, 3, n, tzinfo=timezone.utc)


def application(id=1, **kw):
    return {"id": id, "job_url": f"https://jobs.example.com/{id}", "job_key": None, "company": "Acme", "role_title": "Engineer", "detected_track": "swe_general",
            "mode_used": "quick", "selected_bullet_ids": [], "applied_at": day(1), "notes": None, "shodha_job_id": None, "job_description": None,
            "shodha_unmarked_at": None, **kw}


def bullet(id, **kw):
    return {"id": id, "experience_id": None, "project_id": None, "text": f"Text of {id}", "tracks": ["swe_general"], "skills": [], "priority": 1,
            "verified": True, "position": 0, **kw}


def contact(name, **kw):
    return {"full_name": name, "linkedin_url": f"https://example.com/{name}", "company_name": "Acme", "role_title": "Engineer", "contact_type": "peer",
            "stage": "connected", "last_contacted_at": None, **kw}


def job(**kw):
    return {"id": "", "url": "", "company": "", "title": "", **kw}


BANK = {
    "autofill.bullets": [
        bullet("weak", priority=3, project_id="solo"),
        bullet("second", position=2, experience_id="exp", skills=["py", "mystery"]),
        bullet("first", position=1, project_id="work", text="Cut p99 by 40%,  from 5 ms"),
        bullet("draft", verified=False),
        bullet("untagged", tracks=[]),
    ],
    "autofill.experiences": [{"id": "exp", "company": "Initech", "title": "Developer"}],
    "autofill.projects": [{"id": "work", "experience_id": "exp", "name": "Portal", "stack": ["Go", "Redis"]},
                          {"id": "solo", "experience_id": None, "name": "Toy Kernel", "stack": None}],
    "autofill.skills": [{"id": "py", "name": "Python", "category": "Languages", "tracks": []},
                        {"id": "go", "name": "Go", "category": "Languages", "tracks": ["swe_general"]},
                        {"id": "sv", "name": "SystemVerilog", "category": "Hardware", "tracks": ["fpga_rtl"]}],
}


def fake(tables):
    """A read that answers by table name. A missing table raises what Postgres would, and an exception is raised as it is."""
    def read(sql, args=()):
        assert sql.lower().startswith("select") and "autofill.profile" not in sql and "*" not in sql
        table = re.search(r"from (\w+\.\w+)", sql)[1]
        value = tables.get(table, psycopg.errors.UndefinedTable("db.secret-host.example"))
        if isinstance(value, Exception):
            raise value
        return value
    return read


def ids(result):
    return [b["id"] for b in result["bullets"]]


@pytest.mark.parametrize("sent, listed", [
    ("https://jobs.example.com/acme/eng-1/application", "https://jobs.example.com/acme/eng-1"),
    ("https://www.example.com/jobs/eng-1?utm_source=x&ref=y", "https://example.com/jobs/eng-1/"),
    ("https://acme.example/careers?gh_jid=4567890&utm_source=x", "https://boards.example.com/acme/jobs/4567890"),
    ("https://acme.example/careers?gh_jid=123", "https://acme.example/open?gh_jid=123"),
])
def test_match_by_url(sent, listed):
    found = resume.match([application(2, job_url="https://jobs.example.com/other"), application(1, job_url=sent)], job(url=listed))
    assert (found["id"], found["match"]) == (1, "listing")


def test_job_id_wins_over_url():
    apps = [application(1, job_url="https://jobs.example.com/a"), application(2, shodha_job_id="acme:9")]
    found = resume.match(apps, job(id="acme:9", url="https://jobs.example.com/a"))
    assert (found["id"], found["match"]) == (2, "listing")
    assert "match" not in apps[1]


def test_company_match_picks_closest_title_then_newest():
    apps = [application(1, role_title="Backend Engineer", applied_at=day(2)), application(2, role_title="Backend Engineer", applied_at=day(5)),
            application(3, role_title="Data Analyst", applied_at=day(9)), application(4, role_title="Backend Engineer", applied_at=None)]
    found = resume.match(apps, job(url="https://jobs.example.com/new", company="Acme Inc.", title="Senior Backend Engineer"))
    assert (found["id"], found["match"]) == (2, "company")


@pytest.mark.parametrize("a, b, same", [
    ("Optiver (US)", "Optiver", True), ("Everpure (Pure Storage)", "Pure Storage", True), ("Acme Pte. Ltd.", "ACME", True),
    ("Optiver (US)", "Optiver (Singapore)", True), ("Stripe (US)", "Optiver (US)", False), ("Acme", "Acme Robotics", False),
    ("", "", False), (None, None, False), ("", "Acme", False),
])
def test_same_company(a, b, same):
    assert resume.same_company(a, b) is resume.same_company(b, a) is same


def test_no_match():
    apps = [application(1, company="Acme Robotics"), application(2, company=None, job_url=None), application(3, company="", job_url="")]
    assert resume.match(apps, job(company="Acme")) is None
    assert resume.match(apps, job()) is None
    assert resume.match([], job(company="Acme")) is None


def test_applications_newest_first():
    rows, note = resume.applications(fake({"autofill.applications": [application(1), application(2, applied_at=day(3))]}))
    assert ([r["id"] for r in rows], note) == ([2, 1], "")
    assert resume.applications(fake({"autofill.applications": []})) == ([], "")


def test_tailored_keeps_ids_and_order():
    result = resume.load(fake(BANK), application(mode_used="tailored", selected_bullet_ids=["weak", "untagged", "first"]), "swe")
    assert (result["mode"], ids(result), result["notes"]) == ("tailored", ["weak", "untagged", "first"], [])
    result = resume.load(fake(BANK), application(mode_used="tailored", selected_bullet_ids=["second", "draft", "deleted", "first"]), "swe")
    assert (result["mode"], ids(result)) == ("tailored", ["second", "first"])
    assert result["notes"] == ["2 of the 4 bullets selected for this application no longer exist or are unverified."]


def test_tailored_with_nothing_left_falls_back():
    result = resume.load(fake(BANK), application(mode_used="tailored", selected_bullet_ids=["draft"]), "swe")
    assert (result["mode"], ids(result)) == ("fallback", ["first", "second", "weak"])
    assert "None of the selected bullets remain" in result["notes"][1]


def test_quick_and_fallback_use_the_track():
    quick = resume.load(fake(BANK), application(), "swe")
    assert (quick["mode"], ids(quick), quick["notes"]) == ("quick", ["first", "second", "weak"], [])
    no_ids = resume.load(fake(BANK), application(mode_used="tailored", selected_bullet_ids=None), "swe")
    assert (no_ids["mode"], ids(no_ids), len(no_ids["notes"])) == ("quick", ids(quick), 1)
    fallback = resume.load(fake(BANK), None, "swe")
    assert (fallback["mode"], ids(fallback), fallback["notes"]) == ("fallback", ids(quick), [])


def test_bullet_details_and_skills():
    result = resume.load(fake(BANK), application(mode_used="tailored", selected_bullet_ids=["first", "second", "weak", "untagged"]), "swe")
    first, second, weak, untagged = result["bullets"]
    assert first == {"id": "first", "text": "Cut p99 by 40%,  from 5 ms", "parent": "Portal, Initech", "stack": ["Go", "Redis"], "skills": []}
    assert (second["parent"], second["stack"], second["skills"]) == ("Developer, Initech", [], ["Python", "mystery"])
    assert (weak["parent"], weak["stack"], untagged["parent"]) == ("Toy Kernel", [], "Achievement")
    assert result["skills"] == [{"name": "Python", "category": "Languages", "in_bullets": True}, {"name": "Go", "category": "Languages", "in_bullets": False},
                                {"name": "mystery", "category": "", "in_bullets": True}]


def test_untagged_track_says_so():
    result = resume.load(fake(BANK), application(), "hft")
    assert (result["mode"], set(ids(result))) == ("quick", {"first", "second", "weak", "untagged"})
    assert result["notes"][0] == "The resume bank has no verified bullets for hft_systems, so these come from all tracks."
    assert {s["name"] for s in result["skills"]} == {"Python", "Go", "SystemVerilog", "mystery"}


@pytest.mark.parametrize("read", [None, fake({}), fake(dict.fromkeys([*BANK, "autofill.applications", "outreach.contacts"], StorageError("db.secret-host.example")))])
def test_unreadable_database_degrades(read):
    rows, note = resume.applications(read)
    people, people_note = resume.contacts(read, "Acme")
    result = resume.load(read, application(mode_used="tailored", selected_bullet_ids=["first"]), "swe")
    assert (rows, people, result["mode"], result["bullets"], result["skills"]) == ([], [], "fallback", [], [])
    assert note and people_note and len(result["notes"]) == 1
    assert "secret-host" not in " ".join([note, people_note, *result["notes"]])


def test_empty_bank_and_missing_side_tables():
    assert resume.load(fake({"autofill.bullets": [bullet("draft", verified=False)]}), None, "swe") == {
        "mode": "fallback", "bullets": [], "skills": [], "notes": ["The resume bank has no verified bullets."]}
    result = resume.load(fake({"autofill.bullets": BANK["autofill.bullets"]}), application(), "swe")
    assert (result["mode"], ids(result), len(result["notes"])) == ("quick", ["first", "second", "weak"], 3)
    assert result["bullets"][0]["parent"] == "Unknown"


def test_contacts():
    rows = [contact("never"), contact("old", last_contacted_at=day(1)), contact("new", last_contacted_at=day(8), company_name="Acme Pte Ltd"),
            contact("gone", stage="closed", last_contacted_at=day(9)), contact("other", company_name="Acme Robotics")]
    people, note = resume.contacts(fake({"outreach.contacts": rows}), "Acme (US)")
    assert ([p["name"] for p in people], note) == (["new", "old", "never"], "")
    assert people[0] == {"name": "new", "role": "Engineer", "type": "peer", "stage": "connected", "last_contacted": "2026-03-08", "url": "https://example.com/new"}
    assert people[2]["last_contacted"] is None
    assert resume.contacts(fake({"outreach.contacts": []}), "Acme") == ([], "")
