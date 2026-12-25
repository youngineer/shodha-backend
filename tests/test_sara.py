"""sara from end to end without network or database. Every name, job and bullet is made up."""
import io
import json
import re
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from radar import storage as st
from radar.llm import Gemini, LlmError
from radar.sara import brief, cli, jobs, news
from radar.util import ROOT, load_config

JD = ("You will write SystemVerilog for a packet pipeline and close timing at 400 MHz across several clock domains. "
      "You will own testbenches in cocotb and review designs with the software team. ") * 6
UUID = "7b906b85-554c-4fbd-9d53-371e21aa882e"
RECORD = {"company": "Example Chips (US)", "title": "FPGA Engineer", "url": f"https://jobs.ashbyhq.com/example/{UUID}", "city": "Tokyo", "country": "Japan", "locations": ["Tokyo"],
          "track": "FPGA/RTL", "level": "Mid", "level_basis": "assumed", "min_years": None, "visa": "Yes", "skills": ["SystemVerilog"], "excerpt": "Short text", "desc_complete": True,
          "first_seen": "2026-12-20T00:00:00Z", "closed_at": None}
BANK = {"mode": "tailored", "notes": [], "skills": [{"name": "Verilog", "category": "HDL", "in_bullets": True}, {"name": "cocotb", "category": "Tools", "in_bullets": False}],
        "bullets": [{"id": "fifo", "text": "Built an async FIFO in Verilog and proved it with SVA", "parent": "Packet card", "stack": ["Verilog"], "skills": ["Verilog"]}]}
NEWS = [{"id": "n1", "kind": "news", "title": "Example Chips ships [v2] card", "url": "https://news.example.com/a_(b)", "date": "2026-12-01", "source": "Example News", "snippet": "A new card."}]
ANSWER = {"thesis": "They need packets parsed at line rate. Timing is the hard part.",
          "bullets": [{"id": "fifo", "why": "No depth is given \u2014 expect sizing.", "questions": ["Why Gray code pointers?", "How do you size it?"]}, {"id": "made-up", "why": "x", "questions": ["y"]}],
          "rounds": [{"topic": "CDC", "expect": "Draw a two-flop synchroniser.", "posting_quote": "across several clock domains", "interview_id": ""},
                     {"topic": "Kubernetes", "expect": "Pods.", "posting_quote": "run our Kubernetes fleet", "interview_id": ""}],
          "gaps": [{"skill": "cocotb", "posting_quote": "own testbenches in cocotb", "prepare": "Write one driver."}, {"skill": "Verilog", "posting_quote": "write SystemVerilog for a", "prepare": "x"}],
          "news": [{"id": "n1", "point": "The v2 card shipped, see https://evil.example"}, {"id": "n9", "point": "Invented"}],
          "ask": [{"question": "Who owns timing sign-off?", "basis": "close timing at 400 MHz"}, {"question": "How would you describe the company culture?", "basis": "n1"}]}


@pytest.fixture(autouse=True)
def local(monkeypatch, tmp_path):
    for name in ("CI", "GITHUB_ACTIONS", "DB_SERVICE_URI", "TAVILY_API_KEY", "SARA_MODEL", "SARA_EDITOR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(cli, "load_dotenv", lambda path: None)
    monkeypatch.setenv("SARA_OUTPUT_DIR", str(tmp_path / "out"))
    monkeypatch.setenv("GEMINI_API_KEY", "made-up-key")


@pytest.fixture
def store(tmp_path):
    s = st.JsonStorage(tmp_path / "data", tmp_path / "cache")
    s.save_company("ashby-example", {"jobs": {UUID: {**RECORD, "id": f"ashby-example:{UUID}"}, "2": {**RECORD, "id": "ashby-example:2", "title": "Backend Engineer", "track": "Software", "url": "https://x.example/2"}}})
    s.save_company("a16z", {"jobs": {"ats:9": {**RECORD, "id": "a16z:ats:9"}}})
    s.save_descriptions("ashby-example", {UUID: {"description": JD}})
    return s


@pytest.fixture
def answers(monkeypatch, store):
    """Run the whole command against the made-up store and model. Yields the prompts that were sent."""
    sent = []

    def ask(self, role, prompt, schema, max_output=8192):
        sent.append((role, prompt))
        return ANSWER
    monkeypatch.setattr(Gemini, "ask", ask)
    monkeypatch.setattr(cli, "open_storage", lambda *a, **k: store)
    monkeypatch.setattr(news, "fetch", lambda *a, **k: (NEWS, "made up"))
    return sent


@pytest.mark.parametrize("query, expected", [
    (f"ashby-example:{UUID}", [f"ashby-example:{UUID}"]),
    (f"https://jobs.ashbyhq.com/example/{UUID}/application?utm_source=x", [f"ashby-example:{UUID}"]),
    ("example fpga", [f"ashby-example:{UUID}"]),
    ("exampel backend", ["ashby-example:2"]),
    ("example", ["ashby-example:2", f"ashby-example:{UUID}"]),
    ("nothing like it", []),
    ("https://elsewhere.example/job/1", []),
])
def test_a_job_is_found_by_id_address_or_words_and_copies_are_left_out(store, query, expected):
    assert sorted(j["id"] for j in jobs.search(store.index(), query)) == expected


def test_the_picker_asks_again_until_the_number_is_valid(capsys):
    found = [{"id": str(n), "company": "C", "title": f"T{n}", "city": None, "country": "Japan", "closed_at": None} for n in range(3)]
    replies = iter(["x", "0", "4", "2"])
    assert cli.pick(found, ask=lambda _: next(replies), tty=True)["id"] == "1"
    with pytest.raises(SystemExit) as stop:
        cli.pick(found, tty=False)
    assert "sara 2" in str(stop.value)


@pytest.mark.parametrize("text, expected", [("Example Chips (US)", "example-chips-us"), ("C++/C# Entwickler für Straße", "cpp-csharp-entwickler-fur-strae"), ("東京", "unnamed"), ("../../etc/passwd", "etc-passwd"), ("", "unnamed")])
def test_slug(text, expected):
    assert cli.slug(text) == expected


def test_long_slugs_end_at_a_word():
    assert cli.slug("Graduate FPGA Engineer 2027 Start Chicago Trading Floor") == "graduate-fpga-engineer-2027-start-chicago"


def test_a_dossier_cannot_be_written_inside_the_repo(monkeypatch, tmp_path):
    (tmp_path / "link").symlink_to(ROOT / "data")
    for out in (ROOT / "x.md", ROOT / "data", tmp_path / "link", tmp_path / "link" / "x.md", tmp_path / ".." / ".." / ".." / ".." / ".." / ".." / ROOT.relative_to("/") / "y.md"):
        with pytest.raises(SystemExit, match="Refused"):
            cli.target(RECORD, str(out))
    monkeypatch.setenv("SARA_OUTPUT_DIR", str(ROOT / "site"))
    with pytest.raises(SystemExit, match="Refused"):
        cli.target(RECORD)
    monkeypatch.delenv("SARA_OUTPUT_DIR")
    assert cli.target(RECORD, today="2026-12-25") == (Path.home() / "SARA" / "2026-12-25_example-chips-us_fpga-engineer.md").resolve()


@pytest.mark.parametrize("name", ["CI", "GITHUB_ACTIONS"])
def test_it_refuses_to_run_on_ci(monkeypatch, name):
    monkeypatch.setenv(name, "true")
    with pytest.raises(SystemExit, match="CI machine"):
        cli.main(["x"])


def test_no_workflow_mentions_sara():
    for path in (ROOT / ".github").rglob("*.yml"):
        assert not re.search(r"\bsara\b|SARA_|TAVILY", path.read_text())


def test_the_whole_command_writes_one_private_file(answers, capsys, tmp_path):
    cli.main([f"ashby-example:{UUID}", "--no-open"])
    path = Path(capsys.readouterr().out.strip())
    assert path == tmp_path / "out" / f"{date.today()}_example-chips-us_fpga-engineer.md"
    assert path.stat().st_mode & 0o077 == 0 and len(answers) == 1
    text = path.read_text()
    assert [line for line in text.splitlines() if line.startswith("## ")] == [
        "## 1. Quick brief", "## 2. Resume bullets they will grill you on", "## 3. Likely technical round map and blind spots", "## 4. Recent engineering intel", "## 5. Sharp questions to ask back"]
    assert "No resume bullet was available" in text and "No database is configured" in text


def test_no_news_skips_the_search(answers, monkeypatch, capsys):
    monkeypatch.setattr(news, "fetch", lambda *a, **k: pytest.fail("searched"))
    cli.main([f"ashby-example:{UUID}", "--no-open", "--no-news", "--track", "hft"])
    assert "NEWS\nnone found" in answers[0][1] and "low-latency" in answers[0][1]
    assert "Not searched, because of --no-news." in Path(capsys.readouterr().out.strip()).read_text()


def test_a_job_shodha_never_saw_works_from_a_file_and_from_stdin(answers, monkeypatch, tmp_path, capsys):
    (tmp_path / "jd.txt").write_text(JD)
    cli.main(["--company", "Other Co", "--role", "FPGA Engineer", "--jd-file", str(tmp_path / "jd.txt"), "--no-open"])
    monkeypatch.setattr("sys.stdin", io.StringIO(JD))
    cli.main(["--company", "Other Co", "--role", "RTL Engineer", "--no-open"])
    assert all(p.endswith(("other-co_fpga-engineer.md", "other-co_rtl-engineer.md")) for p in capsys.readouterr().out.split())
    assert len(answers) == 2 and "400 MHz" in answers[1][1]


def test_unsupported_points_are_dropped():
    parts, dropped = brief.clean(ANSWER, {**RECORD, "description": JD}, BANK, NEWS)
    assert [b["bullet"]["id"] for b in parts["bullets"]] == ["fifo"] and parts["bullets"][0]["why"] == "No depth is given, expect sizing."
    assert [r["topic"] for r in parts["rounds"]] == ["CDC"]
    assert [(g["skill"], g["where"]) for g in parts["gaps"]] == [("cocotb", "in your skill list, but no bullet shows it")]
    assert [n["point"] for n in parts["news"]] == ["The v2 card shipped, see"]
    assert [q["question"] for q in parts["ask"]] == ["Who owns timing sign-off?"]
    assert dropped == 5


@pytest.mark.parametrize("answer", [None, [], {}, {"bullets": None, "rounds": "x", "news": [3, None], "ask": [{}]}])
def test_a_broken_answer_does_not_crash(answer):
    assert brief.clean(answer, {**RECORD, "description": JD}, BANK, NEWS)[0]["rounds"] == []


def test_the_page_quotes_the_bullet_and_links_the_source():
    job = {**RECORD, "description": JD}
    app = {"applied_at": datetime(2026, 12, 20, 12, tzinfo=timezone.utc), "match": "company", "role_title": "RTL Engineer", "shodha_unmarked_at": None}
    person = {"name": "Made Up", "role": "RTL Lead", "type": "hiring_manager", "stage": "chatted", "last_contacted": "2026-12-10", "url": ""}
    text = brief.render(job, app, BANK, [person], NEWS, brief.clean(ANSWER, job, BANK, NEWS)[0], "fpga", ["A limit."], "gemini-helium", "2026-12-25")
    assert f"> {BANK['bullets'][0]['text']}\n" in text
    assert "- 2026-12-01, [Example Chips ships v2 card](https://news.example.com/a_%28b%29), Example News:" in text
    assert "20 December 2026" in text and "for RTL Engineer, not this exact listing" in text
    assert "You know: Made Up (RTL Lead, hiring manager, chatted, last contact 2026-12-10)" in text
    assert "\u2014" not in text


@pytest.mark.parametrize("text", [
    "![a](https://evil.example/x.png)", "![a](![b](https://evil.example/x.png))", "![[x](y)](https://evil.example/x.png)", "![a [b] c](//evil.example/x.png)",
    "[![a](//evil.example/x.png)](//evil.example)", "![a](//evil.example/x_(1).png)", "![a](//evil.example/((1)).png)", "![a](//evil.example/x.png \"t (1)\")", "![a](<//evil.example/a)b.png>)",
    "![a][b] [b]: https://evil.example/x.png", "[b]: //evil.example/x.png", "[b]: <//evil.example/x.png>", "[b]:\n/\\evil.example/x.png", "[b]: https:/evil.example/x.png", "![b]",
    "HTTPS://evil.example/x.png", "![a](HtTpS://evil.example/x.png)", "![a](//evil.example/x.png)", "![a](\\\\evil.example/x.png)", "www.evil.example/x.png",
    "<img src=https://evil.example/x.png>", "<IMG SRC='//evil.example/x.png'>", "<img src=//evil.example/x.png", "<img\nsrc=\"//evil.example/x.png\"\n>", "<img/src=//evil.example/x.png>",
    "<i<img>mg src=//evil.example/x.png>", "<b x style=\"background:url(//evil.example/x.png)\">", "<style>@import '//evil.example/x.css'</style>", "<a href=\"//evil.example\">a</a>",
    "<https://evil.example/x>", "<ftp:evil.example>", "<data:text/html,evil>", "ftp://evil.example/x", "file://evil.example/x", "![a](data:image/png;base64,evil)", "data:image/png;base64,evil",
    "![a](&#104;ttps://evil.example/x.png)", "&#104;ttps://evil.example/x.png", "&lt;img src=//evil.example/x.png&gt;", "&amp;lt;img src=//evil.example/x.png&amp;gt;", "!&#91;a&#93;(//evil.example/x.png)",
    "\\<img src=//evil.example/x.png>", "\\\\<img src=//evil.example/x.png>", "![a\\](//evil.example/x.png)", "![a\\]](//evil.example/x.png)", "https\\://evil.example/x.png",
    "![a\nb](\n//evil.example/x.png\n)", "![a](//evil.example/x.png",
])
def test_no_remote_image_or_link_survives(text):
    for around in ("{}", "Before {} after", "{0} {0}"):
        found = brief._plain(around.format(text))
        assert not re.search(r"\]\(|!\[|\]:\s*\S|<[a-z/][^<>]*=|<[a-z]+:|</|<style|\b(?:https?|ftp|file)\\?:/|data:|www\.|&#|&lt", found, re.I), found
        assert brief._plain(found) == found


@pytest.mark.parametrize("text", [
    "C++", "C#", "a < b", "x > 3", "if (a[0]) return", "I/O", "24/7", "AXI4-Lite", "5 ns @ 200 MHz", "the FIFO's depth isn't given", "Zürich, 東京, Привет", "std::vector<int> and std::map<int, std::string>",
    "i<n; i = i + 1", "a<b && c>d", "a <= b, c <- d", "data[7:0]: opcode", "[7:0]: addr[3:0]", "[1]: state::IDLE", "mem[i][j]", "assert(a[1:0] == 2'b01) // note", "R&D, &reg and &regfile;", "data: 8 bits",
    "C:\\work\\rtl", "\\d+", "p99 is ~3 ms, 50% of *all* calls", "std::atomic<bool> x = false",
])
def test_ordinary_technical_text_is_unchanged(text):
    assert brief._plain(text) == text


@pytest.mark.parametrize("text, expected", [("See [the docs](https://x.example/a) now", "See the docs now"), ("![a](![b](https://x.example/y.png)) end", "a end"), ("array[3](note)", "array3"),
                                            ("Deep \u2014 but slow -- here", "Deep, but slow, here"), ("Use <a href='https://x.example'>this</a> card", "Use this card"), (None, "")])
def test_a_link_leaves_only_its_label(text, expected):
    assert brief._plain(text) == expected


def test_no_text_from_outside_brings_an_image_into_the_dossier():
    bad = "![a](![b](//evil.example/x.png)) <img src=//evil.example/x.png> "
    job = {**RECORD, "description": JD, "title": bad + "Engineer", "company": bad + "Chips", "locations": [bad + "Tokyo"], "salary_raw": bad + "100", "url": "https://x.example/) ![a](//evil.example/x.png"}
    item = {**NEWS[0], "title": bad + "News\\", "source": bad + "Paper", "url": "https://x.example/<img src=y>\\"}
    app = {"applied_at": datetime(2026, 12, 20, 12, tzinfo=timezone.utc), "match": "company", "role_title": bad + "RTL Engineer"}
    person = {"name": bad + "Made Up", "role": bad, "type": None, "stage": None, "last_contacted": None}
    answer = json.loads(json.dumps(ANSWER))
    answer["thesis"] = answer["bullets"][0]["why"] = answer["rounds"][0]["expect"] = answer["gaps"][0]["prepare"] = answer["news"][0]["point"] = bad + "Kept."
    answer["rounds"][0]["topic"] = answer["gaps"][0]["skill"] = bad + "cocotb"
    answer["bullets"][0]["questions"] = [bad + "Why?"]
    answer["ask"][0] = {"question": bad + "Who?", "basis": "n1"}
    parts, _ = brief.clean(answer, job, BANK, [item])
    text = brief.render(job, app, BANK, [person], [item], parts, "fpga", [bad + "A limit."], "gemini-helium", "2026-12-25")
    assert "![" not in text and "<img" not in text and text.count("Kept.") == 5 and "Who?" in text
    assert re.findall(r"\]\(([^)]*)\)", text) == ["https://x.example/%29%20!%5Ba%5D%28//evil.example/x.png", *["https://x.example/%3Cimg%20src=y%3E%5C"] * 2]


def test_contacts_never_reach_the_model():
    assert "contact" not in brief.prompt({**RECORD, "contact_name": "Made Up", "contact_email": "a@example.com", "description": JD}, BANK, NEWS, "fpga").split("Fill the fields")[1].split("RESUME (")[0]


class Reply:
    def __init__(self, status, body):
        self.status_code, self.text, self._body = status, json.dumps(body), body

    def json(self):
        return self._body


def test_the_small_model_steps_in_once_when_helium_is_used_up(store):
    asked = []

    def post(url, **kw):
        asked.append(url.split("/models/")[1].split(":")[0])
        if asked[-1] == "gemini-helium":
            return Reply(429, {"error": {"message": "limit per day"}})
        return Reply(200, {"candidates": [{"content": {"parts": [{"text": json.dumps(ANSWER)}]}}]})
    config = load_config("settings.json")["gemini"]
    gemini = Gemini(config, store, 5, post=post, sleep=lambda s: None)
    answer, model, problem = brief.ask(gemini, "p")
    assert asked == ["gemini-helium", "gemini-3.5-flash-lite"] and model == asked[1] and answer == ANSWER and "daily limit" in problem
    assert brief.ask(Gemini(config, store, 5, post=post, sleep=lambda s: None), "p")[1] == "gemini-3.5-flash-lite" and asked.count("gemini-helium") == 1
    assert config["sara"]["requests_per_day"] < 20 and config["sara"]["requests_per_run"] == 1


def test_without_a_key_nothing_is_sent(store, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY")
    with pytest.raises(LlmError, match="not set"):
        brief.ask(Gemini(load_config("settings.json")["gemini"], store, 5, post=lambda *a, **k: pytest.fail("sent")), "p")


def test_the_full_text_comes_from_the_best_source(store, monkeypatch):
    job = {**RECORD, "id": "ashby-example:2", "description": ""}
    app = {"match": "listing", "job_description": JD}
    monkeypatch.setattr(jobs, "fetch_text", lambda *a: ("", "HTTP 404"))
    assert jobs.full_text(store, {**job, "description": JD}, None, {}) == (JD, "")
    assert jobs.full_text(store, job, app, {}) == (JD, "")
    assert jobs.full_text(store, job, {**app, "match": "company"}, {}) == ("Short text", "Only the stored excerpt of the posting was used: HTTP 404.")
    monkeypatch.setattr(jobs, "fetch_text", lambda *a: (JD, ""))
    assert jobs.full_text(store, job, None, {}) == (JD, "")


@pytest.mark.parametrize("track, kind, text, app, expected", [
    ("FPGA/RTL", "HFT / Quant", "", None, "fpga"), ("Software", "HFT / Quant", "", None, "hft"), ("Software", None, "a low-latency gateway", None, "hft"),
    ("Software", None, "a web shop", None, "swe"), ("Software", None, "", {"match": "listing", "detected_track": "fpga_rtl"}, "fpga"), ("Software", None, "", {"match": "company", "detected_track": "fpga_rtl"}, "swe")])
def test_track(track, kind, text, app, expected):
    assert jobs.track_of({"track": track, "company_type": kind, "description": text}, app) == expected


def test_the_editor_starts_detached_and_a_missing_one_is_only_a_note(monkeypatch, tmp_path):
    started = []
    assert cli.open_editor(tmp_path) == ""
    monkeypatch.setenv("SARA_EDITOR", "zed --new")
    monkeypatch.setattr(cli.shutil, "which", lambda name: "/usr/bin/zeditor" if name == "zeditor" else None)
    assert cli.open_editor(tmp_path / "a.md", launch=lambda command, **kw: started.append((command, kw["start_new_session"]))) == ""
    assert started == [(["/usr/bin/zeditor", "--new", str(tmp_path / "a.md")], True)]
    monkeypatch.setenv("SARA_EDITOR", "nothing-here")
    assert "not installed" in cli.open_editor(tmp_path)


@pytest.mark.parametrize("skill, words", [("Verilog", ""), ("cocotb", "in your skill list, but no bullet shows it"), ("cocotb coverage", "the resume has only cocotb"), ("UVM", "not on the resume")])
def test_a_gap_says_where_the_skill_stands(skill, words):
    assert brief._standing(skill, BANK) == words
