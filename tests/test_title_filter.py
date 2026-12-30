"""Titles that are never kept or read, and titles that must always get through."""
import pytest

from radar import pipeline
from radar.classify import is_excluded, track_from_title
from radar.store import CompanyStore
from radar.util import iso, now_utc
from tests.test_pipeline import GOOD, SETTINGS, raw, world  # noqa: F401


@pytest.mark.parametrize("title", [
    "Process Engineer", "Senior Engineer, Process Integration", "Equipment Engineer", "RAM Hardware Equipment Engineer", "Maintenance Engineer",
    "Equipment Technician", "Machine Operator", "Yield Enhancement Engineer", "Lithography Engineer", "Photolithography Engineer", "Etch Engineer",
    "Thin Film Engineer", "Diffusion Engineer", "Implant Engineer", "CMP Engineer", "Metrology Engineer", "Hardware Failure Analysis Engineer",
    "Packaging Engineer", "Assembly Engineer", "Wafer Test Engineer", "Fab Engineer", "Cleanroom Engineer", "Foundry Operations Engineer",
    "Facilities Engineer", "EHS Engineer", "Industrial Engineer", "Manufacturing Engineer", "Production Engineer", "Senior Reliability Engineer",
    "Graduate Engineer, Etch", "Member of Technical Staff, Process Integration",
    "Mechanical Engineer", "Civil Engineer", "Chemical Engineer", "Materials Engineer", "Thermal Engineer", "Structural Engineer", "Optical Engineer",
    "HVAC Engineer", "Electrical Maintenance Engineer", "Field Service Engineer", "Customer Engineer II", "Application Sales Engineer",
    "Supplier Quality Engineer", "Factory QA Engineer", "Quality Control Engineer",
    "Internship - Finance", "Accounting Intern", "HR Intern", "Recruiting Intern", "Legal Intern", "Sales Engineer", "Marketing Intern",
    "Communications Specialist", "Supply Chain Engineer", "SCM Specialist", "Procurement Engineer", "Logistics Engineer", "Buyer", "Production Planner",
    "Customer Support Engineer", "Administrative Assistant", "Project Coordinator", "Office Manager", "Workplace Operations Specialist",
])
def test_these_titles_are_neither_kept_nor_read(title):
    assert track_from_title(title) is None


@pytest.mark.parametrize("title", [
    "Site Reliability Engineer", "SRE, Manufacturing Systems", "Senior Production Engineer - DGX Cloud", "Reliability Engineer, Supercomputing",
    "Senior Network Reliability Engineer", "Storage Production Engineering Manager",
    "Verification Engineer", "Design Verification Engineer", "ASIC Verification Engineer", "RTL Verification Engineer", "Pre-Silicon Validation Engineer",
    "Post-Silicon Validation Engineer", "Formal Verification Engineer", "Emulation Engineer", "FPGA Prototyping Engineer", "Silicon Design Engineer",
    "SoC Design Engineer", "Digital Design Engineer", "RTL Engineer", "FPGA Engineer", "Firmware Engineer", "Embedded Engineer",
    "Computer Architecture Engineer", "Low-Latency Engineer", "HFT Developer", "Quantitative Developer",
    "Software Engineer", "Backend Engineer", "Systems Engineer", "Distributed Systems Engineer", "Kernel Engineer", "Linux Engineer", "Compiler Engineer",
    "Platform Engineer", "Infrastructure Engineer", "DevOps Engineer", "ML Systems Engineer", "AI Systems Engineer",
    "Member of Technical Staff", "Graduate Engineer",
    "Software Engineer, Manufacturing", "Software Engineer, Finance", "Embedded Software Engineer, Field Service", "FPGA Engineer, Wafer Inspection",
    "Firmware Architect, Power and Thermal", "Verification Engineer, Packaging Team", "Optical Systems Engineer", "Digital Materials Engineer",
    "Mechanical Systems Engineer, Python", "SW Customer Engineer", "ADAS Platform Customer Engineering Lead", "Solutions Architect - Financial Services",
])
def test_these_titles_always_get_through(title):
    assert track_from_title(title) is not None and not is_excluded(title)


def test_saved_jobs_with_a_ruled_out_title_are_hidden_and_removed(world):  # noqa: F811
    feed, _ = world
    feed["good"] = [raw(ext, title) for ext, title in (("1", "FPGA Engineer"), ("2", "RTL Engineer"), ("3", "Firmware Engineer"))]
    pipeline.run()
    storage, cid = pipeline.open_storage(pipeline.DATA, pipeline.CACHE), pipeline.company_id(GOOD)
    store = CompanyStore(storage, cid)
    store.jobs["2"]["title"] = "Equipment Engineer"
    store.jobs["3"].update(title="Etch Engineer", closed_at=iso(now_utc()))
    store.save(1)
    assert {j["id"].split(":")[1] for j in storage.open_jobs()} == {"1", "2"}
    assert [j["title"] for j in pipeline.open_jobs(storage, SETTINGS, now_utc())] == ["FPGA Engineer"]

    again = CompanyStore(storage, cid)
    assert set(again.jobs) == {"1", "3"} and not again.never_read
    again.save(1)
    assert set(storage.load_company(cid)["jobs"]) == {"1", "3"}


def test_a_source_with_only_ruled_out_jobs_is_not_new_again(world):  # noqa: F811
    storage = pipeline.open_storage(pipeline.DATA, pipeline.CACHE)
    store = CompanyStore(storage, "good")
    store.jobs = {"1": {"id": "good:1", "ext_id": "1", "company": "Good", "title": "Equipment Engineer", "closed_at": None}}
    store.save(1)
    again = CompanyStore(storage, "good")
    assert not again.jobs and not again.never_read
