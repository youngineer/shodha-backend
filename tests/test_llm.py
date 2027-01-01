"""The Gemini limits, the batches and the overview. No network: every answer is made up here."""
import json
from datetime import datetime, timezone

import pytest

from radar import enrich, trends
from radar.llm import Gemini, LlmError, quota_day
from radar.storage import JsonStorage
from radar.util import iso, load_config, now_utc

SETTINGS = load_config("settings.json")
NOW = now_utc()


class Reply:
    def __init__(self, value, status=200):
        self.status_code = status
        self.text = value if isinstance(value, str) else json.dumps(value)
        self._value = value

    def json(self):
        return {"candidates": [{"content": {"parts": [{"text": json.dumps(self._value)}]}}]}


@pytest.fixture
def make(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-123")

    def build(answer, config=None, day="2026-12-24"):
        clock = {"t": 0.0}
        calls = []

        def post(url, json=None, **kw):
            calls.append((clock["t"], url.split("/models/")[1].split(":")[0], json))
            return answer(url, json) if callable(answer) else answer

        def sleep(seconds):
            clock["t"] += seconds
        g = Gemini(config or SETTINGS["gemini"], JsonStorage(tmp_path / "d", tmp_path / "c"), 5, post=post, sleep=sleep, clock=lambda: clock["t"], today=lambda: day)
        return g, calls
    return build


def job(n, title="FPGA Engineer", **kw):
    return {"id": f"x:{n}", "title": title, "company": "C", "locations": ["Tokyo"], "country": "Japan", "region": "APAC", "track": "FPGA/RTL", "track_basis": "title", "level": "Mid",
            "level_basis": "assumed", "first_seen": iso(NOW), "skills": ["VHDL"], "work_mode": "Unspecified", "work_mode_basis": None, "remote_scope": None, "salary_raw": None,
            "relocation": "Not stated", "desc_complete": True, **kw}


def reading(n, **kw):
    return {"n": n, "track": "FPGA/RTL", "level": "Entry", "fit": "Strong", "fit_reason": "Entry FPGA role", "relocation": "Not stated", "work_mode": "Hybrid", "remote_scope": "Not stated",
            "salary_raw": "", "skills": [], "summary": "Writes RTL.", **kw}


def test_the_shipped_limits_stay_under_the_free_tier():
    small, large = SETTINGS["gemini"]["jobs"], SETTINGS["gemini"]["overview"]
    assert (small["model"], large["model"]) == ("gemini-3.5-flash-lite", "gemini-helium")
    assert small["requests_per_minute"] <= 12 and small["requests_per_day"] < 500 and small["tokens_per_minute"] < 250_000
    assert large["requests_per_minute"] < 5 and large["requests_per_day"] <= 16 and large["requests_per_run"] == 1 and large["attempts"] == 1
    assert small["requests_per_run"] * SETTINGS["schedule"]["runs_per_day"] <= 460
    assert small["jobs_per_request"] * small["characters_per_job"] / 3 * small["requests_per_minute"] < 250_000


def test_never_more_than_the_limit_in_any_minute(make):
    g, calls = make(Reply({"ok": 1}))
    for _ in range(35):
        g.ask("jobs", "hello", {})
    times = [t for t, _, _ in calls]
    assert max(sum(1 for t in times if start <= t < start + 60) for start in times) <= SETTINGS["gemini"]["jobs"]["requests_per_minute"]


def test_token_limit_slows_down(make):
    config = {**SETTINGS["gemini"], "jobs": {**SETTINGS["gemini"]["jobs"], "tokens_per_minute": 30_000}}
    g, calls = make(Reply({}), config)
    for _ in range(3):
        g.ask("jobs", "x" * 60_000, {}, max_output=400)
    assert calls[1][0] - calls[0][0] >= 60


def test_backs_off_on_429_then_succeeds(make):
    answers = iter([Reply('{"error": {"message": "slow down", "details": [{"retryDelay": "20s"}]}}', 429), Reply({"ok": 1})])
    g, calls = make(lambda url, body: next(answers))
    assert g.ask("jobs", "hi", {}) == {"ok": 1}
    assert calls[1][0] - calls[0][0] >= 20 and g.used_today("jobs") == 2


def test_a_daily_429_stops_the_model_until_tomorrow(make):
    g, calls = make(Reply('{"error": {"message": "quota", "details": [{"quotaId": "GenerateRequestsPerDayPerProject"}]}}', 429))
    with pytest.raises(LlmError):
        g.ask("jobs", "hi", {})
    assert g.left("jobs") == 0 and len(calls) == 1


def test_daily_count_survives_a_restart(make):
    g, _ = make(Reply({}))
    g.ask("overview", "hi", {})
    again, _ = make(Reply({}))
    assert again.used_today("overview") == 1 and again.left("overview") == 1
    assert g.left("overview") == 0  # one request per run
    tomorrow, _ = make(Reply({}), day="2026-12-25")
    assert tomorrow.used_today("overview") == 0


def test_the_day_starts_at_midnight_pacific():
    assert quota_day(datetime(2026, 12, 24, 7, 59, tzinfo=timezone.utc)) == "2026-12-23"
    assert quota_day(datetime(2026, 12, 24, 8, 1, tzinfo=timezone.utc)) == "2026-12-24"


def test_jobs_are_read_in_batches(make):
    g, calls = make(lambda url, body: Reply({"jobs": [reading(n) for n in range(1, body["contents"][0]["parts"][0]["text"].count("<<<") + 1)]}))
    done, note = enrich.run([(job(n), "Design FPGA logic. " * 20) for n in range(30)], g, SETTINGS, NOW, log=lambda m: None)
    assert len(done) == 30 and len(calls) == 3 and {m for _, m, _ in calls} == {"gemini-3.5-flash-lite"}


def test_unsupported_claims_are_thrown_away():
    text = "We offer relocation support. Pay: S$5,000 to S$7,500 per month. Contact Mei Tan. Tools: Vivado."
    good = enrich.clean(reading(1, salary_raw="S$5,000 to S$7,500", relocation="Yes", relocation_quote="We offer relocation support", contact_name="Mei Tan", skills=["Vivado", "Kubernetes"]), text)
    assert good["salary"]["salary_max"] == 7500 and good["relocation"] == "Yes" and good["contact_name"] == "Mei Tan" and good["skills"] == ["Vivado"]
    bad = enrich.clean(reading(1, salary_raw="$150,000 - $180,000", salary_min=150000, relocation="Yes", relocation_quote="Free flights", contact_name="John Doe"), text)
    assert "salary" not in bad and bad["relocation"] == "Not stated" and bad["contact_name"] == ""


def test_the_model_does_not_overrule_the_feed_or_a_clear_title():
    ai = enrich.clean(reading(1, work_mode="Remote", level="Senior", track="Software"), "text")
    firm = enrich.apply({**job(1), "work_mode": "On-site", "work_mode_basis": "source", "level": "Entry", "level_basis": "title", "ai": ai})
    assert (firm["work_mode"], firm["level"], firm["track"]) == ("On-site", "Entry", "FPGA/RTL")
    open_ = enrich.apply({**job(1), "track_basis": "description", "ai": ai})
    assert (open_["work_mode"], open_["level"], open_["track"]) == ("Remote", "Senior", "Software")


def stats():
    jobs = [{**job(n), "opened_at": iso(NOW), "posted_at": None, "company_type": "Enterprise", "visa": "Yes"} for n in range(8)]
    return trends.compute(jobs, NOW, iso(NOW))


OVERVIEW = {name: f"About {name}." for name in trends.WINDOWS}


def test_one_overview_request_covers_all_windows(make):
    g, calls = make(Reply(OVERVIEW))
    doc, health = trends.write_overview(g, stats(), {}, NOW, fresh=3)
    assert set(doc["overviews"]) == set(trends.WINDOWS) and doc["model"] == "gemini-helium" and health["status"] == "ok"
    assert [m for _, m, _ in calls] == ["gemini-helium"]


def test_no_new_jobs_means_no_request_unless_forced(make):
    g, calls = make(Reply(OVERVIEW))
    saved = {"overviews": {"daily": "old"}, "generated_at": iso(NOW)}
    assert trends.write_overview(g, stats(), saved, NOW, fresh=0)[0] is saved and not calls
    assert trends.write_overview(g, stats(), saved, NOW, fresh=0, force=True)[0]["overviews"] == OVERVIEW and len(calls) == 1


def test_overview_falls_back_to_the_small_model_then_to_the_last_one(make):
    limited = Reply('{"error": {"message": "quota"}}', 429)
    g, calls = make(lambda url, body: limited if "helium" in url else Reply(OVERVIEW))
    doc, _ = trends.write_overview(g, stats(), {}, NOW, fresh=1, log=lambda m: None)
    assert doc["model"] == "gemini-3.5-flash-lite" and [m for _, m, _ in calls] == ["gemini-helium", "gemini-3.5-flash-lite"]
    g, _ = make(Reply("bad", 400))
    saved = {"overviews": {"daily": "old"}, "generated_at": "2026-12-20T00:00:00Z"}
    kept, health = trends.write_overview(g, stats(), saved, NOW, fresh=1, log=lambda m: None)
    assert kept is saved and health["status"] == "failed" and "2026-12-20" in health["note"]


def test_scattered_failures_do_not_stop_the_reading_but_three_in_a_row_do(make):
    turn = {"n": 0}

    def flaky(url, body):
        turn["n"] += 1
        return Reply("busy", 503) if turn["n"] % 4 else Reply({"jobs": [{"n": 1, "track": "FPGA/RTL"}]})  # every fourth request works
    g, _ = make(flaky)
    queue = [(job(n), "Design FPGA logic.") for n in range(12 * 12)]
    done, _ = enrich.run(queue, g, SETTINGS, NOW, log=lambda m: None)
    assert len(done) == 6  # every other batch, where three failures in total would have stopped it at 3
    g, calls = make(Reply("busy", 503))
    done, note = enrich.run(queue, g, SETTINGS, NOW, log=lambda m: None)
    assert not done and len(calls) == 9 and "503" in note


def outcome_of(g, count=2 * 12, usage=None):
    g.usage, outcome = usage or {}, {}  # the clients of one test share their saved counters
    done, _ = enrich.run([(job(n), "Design FPGA logic.") for n in range(count)], g, SETTINGS, NOW, log=lambda m: None, outcome=outcome)
    return len(done), outcome


def test_an_error_is_told_apart_from_a_used_up_allowance(make):
    good = lambda url, body: Reply({"jobs": [{"n": 1, "track": "FPGA/RTL"}]})  # noqa: E731
    assert outcome_of(make(good)[0]) == (2, {"failed": False, "out_of_quota": False})
    for broken in (Reply("busy", 503), Reply("bad key", 403), Reply("not json")):
        assert outcome_of(make(broken)[0]) == (0, {"failed": True, "out_of_quota": False})
    assert outcome_of(make(Reply('{"error": {"message": "quota, per day"}}', 429))[0]) == (0, {"failed": False, "out_of_quota": True})
    turn = iter([Reply("bad", 400)] + [Reply({"jobs": [{"n": 1, "track": "FPGA/RTL"}]})] * 9)
    assert outcome_of(make(lambda url, body: next(turn))[0], 3 * 12) == (2, {"failed": False, "out_of_quota": False})  # one bad batch


def test_only_the_allowance_of_the_day_counts_as_out_of_quota(make):
    good = lambda url, body: Reply({"jobs": [{"n": 1, "track": "FPGA/RTL"}]})  # noqa: E731
    limits = SETTINGS["gemini"]["jobs"]
    g, _ = make(good)
    g.sent[limits["model"]] = limits["requests_per_run"] - 1
    assert outcome_of(g) == (0, {"failed": False, "out_of_quota": False})  # the rest waits for the next run, as on any busy day
    g, _ = make(good)
    assert outcome_of(g, usage={g._today(): {limits["model"]: limits["requests_per_day"] - 1}}) == (0, {"failed": False, "out_of_quota": True})


def test_an_overview_is_out_of_quota_only_if_both_models_are(make):
    limited, bad = Reply('{"error": {"message": "quota, per day"}}', 429), Reply("bad", 400)
    for first, second, expected in ((limited, limited, True), (limited, bad, False), (bad, limited, False)):
        g, _ = make(lambda url, body, a=first, b=second: a if "helium" in url else b)
        g.usage = {}
        _, health = trends.write_overview(g, stats(), {}, NOW, fresh=1, log=lambda m: None)
        assert health["status"] == "failed" and health.get("out_of_quota", False) is expected


def test_ai_gateway_routes_and_sends_headers(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-123")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "acct-42")
    monkeypatch.setenv("CF_AI_GATEWAY_ID", "shodha-gw")
    monkeypatch.setenv("CF_AI_GATEWAY_TOKEN", "gw-secret-token")
    seen = []

    def post(url, headers=None, **kw):
        seen.append((url, headers))
        return Reply({"ok": 1})

    g = Gemini(SETTINGS["gemini"], JsonStorage(tmp_path / "d", tmp_path / "c"), 5, post=post, sleep=lambda s: None, clock=lambda: 0.0, today=lambda: "2026-12-24")
    assert g.uses_gateway and g.ask("jobs", "hi", {}) == {"ok": 1}
    url, headers = seen[0]
    assert url == "https://gateway.ai.cloudflare.com/v1/acct-42/shodha-gw/google-ai-studio/v1beta/models/gemini-3.5-flash-lite:generateContent"
    assert headers["x-goog-api-key"] == "test-key-123"
    assert headers["cf-aig-authorization"] == "Bearer gw-secret-token"
    assert headers["cf-aig-cache-ttl"] == "3600"


def test_ai_gateway_falls_back_to_direct_on_503_or_network_error(tmp_path, monkeypatch):
    import requests
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-123")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "acct-42")
    monkeypatch.setenv("CF_AI_GATEWAY_ID", "shodha-gw")
    urls = []

    def post_503(url, headers=None, **kw):
        urls.append(url)
        return Reply("unavailable", 503) if "gateway.ai.cloudflare.com" in url else Reply({"ok": "direct-503"})

    g = Gemini(SETTINGS["gemini"], JsonStorage(tmp_path / "d1", tmp_path / "c1"), 5, post=post_503, sleep=lambda s: None, clock=lambda: 0.0, today=lambda: "2026-12-24")
    assert g.ask("jobs", "hi", {}) == {"ok": "direct-503"}
    assert len(urls) == 2 and "gateway.ai.cloudflare.com" in urls[0] and "generativelanguage.googleapis.com" in urls[1]
    assert g.used_today("jobs") == 1  # fallback did not double-count quota

    urls.clear()

    def post_err(url, headers=None, **kw):
        urls.append(url)
        if "gateway.ai.cloudflare.com" in url:
            raise requests.ConnectionError("gateway down")
        return Reply({"ok": "direct-err"})

    g2 = Gemini(SETTINGS["gemini"], JsonStorage(tmp_path / "d2", tmp_path / "c2"), 5, post=post_err, sleep=lambda s: None, clock=lambda: 0.0, today=lambda: "2026-12-24")
    assert g2.ask("jobs", "hi", {}) == {"ok": "direct-err"}
    assert len(urls) == 2 and "generativelanguage.googleapis.com" in urls[1]
