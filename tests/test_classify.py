import pytest

from radar.classify import (classify_level, classify_track, find_contact_email, is_for_me, match_skills, parse_visa,
                            parse_years, score_job, score_max, score_points, track_from_title)
from radar.util import load_config

SETTINGS = load_config("settings.json")


@pytest.mark.parametrize("text,expected", [
    ("3+ years of experience in RTL design", 3),
    ("2-4 years of relevant experience", 2),
    ("2 – 4 years' experience with Verilog", 2),
    ("Minimum of five (5) years of professional experience", 5),
    ("At least two years experience in software development", 2),
    ("1 to 3 yrs of industry experience", 1),
    ("0-2 years of experience", 0),
    ("Up to 2 years of professional experience", 0),
    ("Bachelor's degree with 5+ years of experience, or Master's degree with 3+ years of experience", 3),
    ("BS with 4+ years, MS with 2+ years, or PhD with 0 years of experience", 2),
    ("8+ years of experience with a Bachelor's, 6+ years with a Master's, or 3+ years with a PhD", 6),
    ("PhD with 1+ years of experience", None),
    ("Bachelor's and 3+ years of experience\nPhD and 1+ years of experience", 3),
    ("5+ years of software engineering experience\n2+ years of experience with Python", 5),
    ("Requirements:\n2+ years of experience in FPGA design\nPreferred qualifications:\n6+ years of experience", 2),
    ("5+ years of experience preferred", None),
    ("Minimum of 2 years of demonstrated and on the job software development experience preferably in C++", 2),
    ("Typically 5+ years in infrastructure, platform or systems engineering", 5),
    ("5 to 8+ years applying machine learning and quantitative research", 5),
    ("- Have 4+ years in data infrastructure engineering", 4),
    ("- Have 5+ years of technical consulting or security architecture", 5),
    ("We have a 25+ year track record of innovation", None),
    ("Social events, including a company trip every two years", None),
    ("5+ years of experience (preferred)", None),
    ("3+ years of C++ server-side development on Linux (C++ 14 or later desirable)", 3),
    ("We have been building chips for over 30 years with an experienced team", None),
    ("Our company has 25 years of experience in the industry. We have offices worldwide", None),
    ("A four-year degree in engineering is required", None),
    ("Must be at least 18 years old", None),
    ("20+ years in silicon, system, or platform validation, including 10+ years in technical leadership", 20),
    ("Building on more than 20 years of electro-optical and infrared systems innovation from Geost", None),
    ("We are looking for a developer with 3+ years of experience in a trading environment", 3),
    ("Have at least 1-5+ years of experience building and shipping software end to end, ideally at a startup", 1),
    ("3-7 years of experience in quantitative software development, preferably in options", 3),
    ("Experience\n6-10 years\nJob Summary", 6),
    ("Our hardware will make this available 3-5 years sooner for people working in industry", None),
    ("実務経験3年以上", 3),
    ("No prior experience required", 0),
    ("", None),
])
def test_years(text, expected):
    assert parse_years(text)["min"] == expected


def test_years_keeps_each_degree_figure():
    got = parse_years("Bachelor's degree with 5+ years of experience, or Master's degree with 3+ years of experience")
    assert got["by_degree"] == {"bachelor": 5, "master": 3}


@pytest.mark.parametrize("title,years,expected", [
    ("FPGA Engineer Intern", None, "Intern"),
    ("Internal Tools Software Engineer", None, "Mid"),
    ("Software Engineer I", 3, "Entry"),
    ("Software Engineer II", None, "Mid"),
    ("Software Engineer III", None, "Senior"),
    ("Graduate FPGA Engineer", None, "Entry"),
    ("Digital IC Design Engineer (New Grad)", None, "Entry"),
    ("Senior Staff Design Engineer", None, "Staff+"),
    ("Sr. FPGA Design Engineer", None, "Senior"),
    ("Principal RTL Engineer", 2, "Staff+"),
    ("Member of Technical Staff", 1, "Entry"),
    ("Senior Member of Technical Staff", None, "Senior"),
    ("Engineering Manager, FPGA", None, "Manager"),
    ("Associate Director, ASIC", None, "Manager"),
    ("FPGA Design Engineer (Associate, Experienced, or Senior)", None, "Entry"),
    ("Senior/Staff FPGA Design Engineer", None, "Senior"),
    ("Micro-Architect and RTL Designer", 2, "Mid"),
    ("SoC Architect", None, "Staff+"),
    ("FPGA Engineer", 1, "Entry"),
    ("FPGA Engineer", 3, "Mid"),
    ("FPGA Engineer", 6, "Senior"),
    ("FPGA Engineer", None, "Mid"),
])
def test_level(title, years, expected):
    assert classify_level(title, years)[0] == expected


@pytest.mark.parametrize("text,expected", [
    ("We are unable to sponsor visas for this role.", "No"),
    ("We are unable to sponsor or take over sponsorship of an employment visa at this time.", "No"),
    ("Visa sponsorship is not available for this position.", "No"),
    ("Applicants must be authorized to work in the US without the need for sponsorship.", "No"),
    ("This position is not eligible for Intel immigration sponsorship.", "No"),
    ("No visa sponsorship.", "No"),
    ("The company will not provide sponsorship for this role.", "No"),
    ("You must be a U.S. citizen.", "No"),
    ("Must have full working rights in Australia.", "No"),
    ("U.S. citizenship is required.", "No"),
    ("Visa sponsorship is available for this role.", "Yes"),
    ("We offer visa sponsorship and relocation support.", "Yes"),
    ("We will sponsor your work visa.", "Yes"),
    ("Benefits include relocation assistance and visa support.", "Yes"),
    ("Sponsorship is available but not guaranteed for every visa type.", "Yes"),
    ("Will you now or in the future require visa sponsorship?", "Not stated"),
    ("You will integrate Visa and Mastercard payment rails.", "Not stated"),
    ("We offer company-sponsored health insurance.", "Not stated"),
    ("Join our sponsored sports clubs.", "Not stated"),
    ("Relocation support is available for candidates who are authorized to work for a U.S. employer.", "Not stated"),
    ("Due to U.S. immigration and visa restrictions, some candidates may not be eligible to obtain the U.S. business visa.", "Not stated"),
    ("Open to overseas candidates/Visa Support", "Yes"),
    ("Unfortunately, we are unable to provide visa sponsorship or support visa applications for this role.", "No"),
    ("We do not discriminate on the basis of citizenship or immigration status.", "Not stated"),
    ("", "Not stated"),
])
def test_visa(text, expected):
    status, evidence = parse_visa(text)
    assert status == expected
    assert (evidence is None) == (expected == "Not stated")


def test_visa_negative_beats_general_positive():
    assert parse_visa("We sponsor work visas for some roles.\nWe cannot sponsor a visa for this role.")[0] == "No"


@pytest.mark.parametrize("title,expected", [
    ("FPGA Engineer", "FPGA/RTL"),
    ("RTL Design Engineer", "FPGA/RTL"),
    ("Digital Design Engineer", "FPGA/RTL"),
    ("FPGA Engineering Manager", "FPGA/RTL"),
    ("ASIC Digital Design Engineer", "FPGA/RTL"),
    ("Design Verification Engineer", "ASIC/Verification"),
    ("RTL Verification Engineer", "ASIC/Verification"),
    ("Physical Design Engineer", "ASIC/Verification"),
    ("Analog IC Design Engineer", "ASIC/Verification"),
    ("Embedded Software Engineer", "Embedded/Firmware"),
    ("Firmware Engineer", "Embedded/Firmware"),
    ("Software Engineer, Backend", "Software"),
    ("Backend Engineer", "Software"),
    ("C++ Developer", "Software"),
    ("Principal Cybersecurity Engineer", "Software"),
    ("Machine Learning Intern", "Software"),
    ("Post-Silicon Validation Engineer", "Other Relevant"),
    ("Emulation Engineer", "Other Relevant"),
    ("Hardware Engineer", "Other Relevant"),
    ("Technical Recruiter, Hardware", None),
    ("Product Manager, Embedded", None),
    ("Mechanical Engineer", "maybe"),
    ("Office Coordinator", None),
    ("Director, Engineering IT Operations", None),
    ("Embedded Lab Technician", None),
    ("Electronic Trading Engineer", "maybe"),
])
def test_track_from_title(title, expected):
    assert track_from_title(title) == expected


def test_generic_title_needs_supporting_description():
    assert classify_track("Design Engineer", "Write RTL in SystemVerilog and VHDL. Target Xilinx FPGA with Vivado. FPGA lab work.") == "FPGA/RTL"
    assert classify_track("Design Engineer", "Design sheet metal parts in SolidWorks.") is None


def test_skills():
    got = match_skills("FPGA Engineer", "C/C++, Python, SystemVerilog, AXI4, PCIe Gen5, DDR4, Git and Tcl.")
    assert {"C", "C++", "Python", "SystemVerilog", "AXI", "PCIe", "DDR", "Git", "Tcl"} <= set(got)
    assert "Verilog" not in match_skills("", "SystemVerilog only")
    assert "Java" not in match_skills("", "JavaScript only")
    assert "C" not in match_skills("", "Series C funding, C-suite, USB-C, C++ and C#")
    assert "Go" not in match_skills("", "Go beyond the brief and go to market")


def test_contact_email():
    assert find_contact_email("Send your CV to jobs@example-chip.com today") == "jobs@example-chip.com"
    assert find_contact_email("To request an accommodation, email hr@chip.com") is None
    assert find_contact_email("Contact accommodations@chip.com or privacy@chip.com or no-reply@chip.com") is None
    assert find_contact_email("Beware of fraud. We only write from talent@chip.com") is None
    assert find_contact_email("Please report any suspicious activity to recruiting@chip.com") is None
    assert find_contact_email("No address here") is None


def job(**kw):
    return {"track": "FPGA/RTL", "level": "Mid", "min_years": None, "region": "APAC", "visa": "Not stated", **kw}


def test_for_me():
    assert is_for_me(job(), SETTINGS)
    assert is_for_me(job(min_years=2), SETTINGS)
    assert is_for_me(job(track="Software", level="Entry"), SETTINGS)
    assert not is_for_me(job(min_years=3), SETTINGS)
    assert not is_for_me(job(track="ASIC/Verification"), SETTINGS)
    for level in ("Intern", "Senior", "Staff+", "Manager"):
        assert not is_for_me(job(level=level), SETTINGS)


def test_for_me_jobs_always_rank_apac_then_other_then_india():
    options = [job(track=t, level=lv, min_years=y, visa=v)
               for t in SETTINGS["for_me"]["tracks"] for lv in ("Entry", "Mid") for y in (None, 0, 1, 2)
               for v in ("Yes", "No", "Not stated")]
    scores = {r: [score_job({**o, "region": r}, SETTINGS) for o in options] for r in ("APAC", "Other", "India")}
    assert min(scores["APAC"]) > max(scores["Other"])
    assert min(scores["Other"]) > max(scores["India"])
    assert max(scores["APAC"]) == 100


def test_software_excludes_network_and_datacenter_roles():
    assert track_from_title("Network Engineer") != "Software"
    assert track_from_title("Data Center Engineer") != "Software"
    assert track_from_title("Linux Engineer") == "Software"


def test_level_programme_titles():
    assert classify_level("C++ Software Engineer, Early Careers", 2)[0] == "Entry"
    assert classify_level("2027 Launchpad Software Engineer Program", None)[0] == "Entry"


def test_score_points_add_up_and_stay_within_their_maximum():
    best = score_max(SETTINGS)
    for region in ("APAC", "Other", "India"):
        for level, years in (("Mid", 0), ("Mid", None), ("Entry", None), ("Senior", 1), ("Manager", 12)):
            job = {"region": region, "visa": "Yes", "track": "FPGA/RTL", "level": level, "min_years": years}
            points = score_points(job, SETTINGS)
            assert sum(points.values()) == score_job(job, SETTINGS)
            assert all(0 <= points[k] <= best[k] for k in best)
    assert sum(best.values()) == 100


@pytest.mark.parametrize("title, relevant", [
    ("Assistant Vice President, Full Stack Engineer", True), ("Assistant Principal Engineer (FPGA)", True), ("Assistant Manager, Software Engineering", True),
    ("Research Assistant (Embedded Systems)", False), ("Executive Assistant to the VP Software", False)])
def test_assistant_as_a_grade_and_as_a_role(title, relevant):
    assert bool(track_from_title(title)) == relevant
