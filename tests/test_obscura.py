"""Tests for the optional Obscura Tier 2 JS-rendering fallback and Http.get_text() hook."""
import asyncio
import json
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
import requests

from radar import obscura
from radar.http import Http, RobotsDenied
from radar.util import load_config

SPA_NEXT = '<!doctype html><html><head><title>Careers</title></head><body><div id="__next"></div><script src="/_next/static/app.js"></script></body></html>'
SPA_ROOT = '<html><body><div id="root">Loading...</div><script src="/bundle.js"></script></body></html>'
SPA_NOSCRIPT = '<html><body><noscript>You need to enable JavaScript to run this app.</noscript><div id="app"></div></body></html>'
SHORT_HTML = "<html><body></body></html>"
SSR_NEXT = (
    '<!doctype html><html><body><div id="__next"><h1>Open Positions at Acme</h1>'
    + "<p>Senior FPGA Engineer, Embedded Systems Engineer, Verification Lead, Singapore, Tokyo, Zurich.</p>" * 8
    + "</div><noscript>Please enable JavaScript for interactive filters.</noscript></body></html>"
)
RENDERED_HTML = "<html><body><h1>Careers</h1><a href='https://jobs.ashbyhq.com/acme'>Open Roles</a></body></html>"


class _FakeResponse:
    def __init__(self, body, status=200, content_type="text/html; charset=utf-8"):
        self.status_code = status
        self.text = body
        self.headers = {"Content-Type": content_type}
        self.encoding = "utf-8"

    def json(self):
        return json.loads(self.text)


class _FakeAsyncProcess:
    def __init__(self, stdout="", stderr="", returncode=0, delay=0.0):
        self._stdout = stdout.encode("utf-8")
        self._stderr = stderr.encode("utf-8")
        self.returncode = returncode
        self._delay = delay
        self.killed = False

    async def communicate(self):
        if self._delay:
            await asyncio.sleep(self._delay)
        return self._stdout, self._stderr

    def kill(self):
        self.killed = True

    async def wait(self):
        return self.returncode


@pytest.mark.parametrize("html", [SPA_NEXT, SPA_ROOT, SPA_NOSCRIPT, SHORT_HTML])
def test_needs_js_fallback_detects_empty_spa_shells(html):
    assert obscura.needs_js_fallback(html) is True


@pytest.mark.parametrize(
    "text",
    [
        "",
        None,
        "plain text without tags",
        '{"jobs": []}',
        '<?xml version="1.0"?><urlset><url><loc>https://example.com/job/1</loc></url></urlset>',
        "<rss version='2.0'><channel><item><title>Job</title></item></channel></rss>",
        "<feed xmlns='http://www.w3.org/2005/Atom'><entry><title>Job</title></entry></feed>",
        SSR_NEXT,
    ],
)
def test_needs_js_fallback_ignores_non_html_xml_and_populated_ssr(text):
    assert obscura.needs_js_fallback(text) is False


def test_is_enabled_respects_binary_config_and_env(monkeypatch):
    monkeypatch.delenv(obscura.ENV_FLAG, raising=False)
    monkeypatch.setattr(obscura.shutil, "which", lambda name: "/usr/local/bin/obscura")
    assert obscura.is_enabled() is True
    assert obscura.is_enabled({"enabled": False}) is False

    monkeypatch.setenv(obscura.ENV_FLAG, "0")
    assert obscura.is_enabled({"enabled": True}) is False

    monkeypatch.setenv(obscura.ENV_FLAG, "1")
    assert obscura.is_enabled({"enabled": False}) is True

    monkeypatch.setattr(obscura.shutil, "which", lambda name: None)
    assert obscura.is_enabled({"enabled": True}) is False


def test_render_html_success_and_cli_flags(monkeypatch):
    seen = []
    monkeypatch.setattr(obscura.shutil, "which", lambda name: "/opt/obscura/obscura")

    def fake_run(cmd, **kwargs):
        seen.append((cmd, kwargs))
        return subprocess.CompletedProcess(cmd, 0, stdout=RENDERED_HTML, stderr="")

    monkeypatch.setattr(obscura.subprocess, "run", fake_run)
    guard = obscura.ObscuraGuard({"max_concurrency": 2, "timeout_sec": 25, "stealth": True})
    assert guard.render_html("https://spa.example/careers") == RENDERED_HTML
    cmd, kwargs = seen[0]
    assert cmd == ["/opt/obscura/obscura", "fetch", "--quiet", "--dump", "html", "--timeout", "25", "--stealth", "https://spa.example/careers"]
    assert kwargs["process_group"] == 0

    assert obscura.render_html("https://spa.example/other", timeout_sec=15, stealth=False, guard=guard) == RENDERED_HTML
    assert "--stealth" not in seen[1][0]


def test_render_html_missing_binary_is_non_fatal(monkeypatch, caplog):
    monkeypatch.setattr(obscura.shutil, "which", lambda name: None)
    guard = obscura.ObscuraGuard()
    with caplog.at_level("WARNING"):
        assert guard.render_html("https://spa.example/careers") is None
    assert "not found" in caplog.text


def test_render_html_timeout_and_nonzero_exit_trip_per_host_circuit_breaker(monkeypatch):
    calls = []
    monkeypatch.setattr(obscura.shutil, "which", lambda name: "/opt/obscura/obscura")

    def fake_run(cmd, **kwargs):
        calls.append(cmd[-1])
        url = cmd[-1]
        if "bad.example" in url:
            if len(calls) == 1:
                raise subprocess.TimeoutExpired(cmd, 5)
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="Error: failed")
        return subprocess.CompletedProcess(cmd, 0, stdout=RENDERED_HTML, stderr="")

    monkeypatch.setattr(obscura.subprocess, "run", fake_run)
    guard = obscura.ObscuraGuard({"failures_before_stopping_host": 3, "timeout_sec": 5})

    assert guard.render_html("https://bad.example/1") is None
    assert guard.render_html("https://bad.example/2") is None
    assert guard.render_html("https://bad.example/3") is None
    assert guard.tripped("bad.example") is True
    # 4th call short-circuits without spawning subprocess
    assert guard.render_html("https://bad.example/4") is None
    assert calls.count("https://bad.example/4") == 0
    # Other hosts are unaffected
    assert guard.render_html("https://good.example/careers") == RENDERED_HTML


def test_render_html_success_resets_consecutive_failure_counter(monkeypatch):
    outcomes = iter([
        subprocess.CompletedProcess([], 1, stdout="", stderr="boom"),
        subprocess.CompletedProcess([], 1, stdout="", stderr="boom"),
        subprocess.CompletedProcess([], 0, stdout=RENDERED_HTML, stderr=""),
        subprocess.CompletedProcess([], 1, stdout="", stderr="boom"),
        subprocess.CompletedProcess([], 1, stdout="", stderr="boom"),
    ])
    monkeypatch.setattr(obscura.shutil, "which", lambda name: "/opt/obscura/obscura")
    monkeypatch.setattr(obscura.subprocess, "run", lambda cmd, **kw: next(outcomes))
    guard = obscura.ObscuraGuard({"failures_before_stopping_host": 3})

    assert guard.render_html("https://flaky.example/1") is None
    assert guard.render_html("https://flaky.example/2") is None
    assert guard.render_html("https://flaky.example/3") == RENDERED_HTML
    assert guard.render_html("https://flaky.example/4") is None
    assert guard.render_html("https://flaky.example/5") is None
    assert guard.tripped("flaky.example") is False


def test_render_html_semaphore_caps_parallel_subprocesses(monkeypatch):
    monkeypatch.setattr(obscura.shutil, "which", lambda name: "/opt/obscura/obscura")
    lock = threading.Lock()
    active = 0
    peak = 0

    def slow_run(cmd, **kwargs):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.05)
        with lock:
            active -= 1
        return subprocess.CompletedProcess(cmd, 0, stdout=RENDERED_HTML, stderr="")

    monkeypatch.setattr(obscura.subprocess, "run", slow_run)
    guard = obscura.ObscuraGuard({"max_concurrency": 2})

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda i: guard.render_html(f"https://host{i}.example/jobs"), range(6)))

    assert results == [RENDERED_HTML] * 6
    assert peak <= 2


def test_scrape_with_obscura_success_and_batch_chunking(monkeypatch):
    seen_cmds = []
    monkeypatch.setattr(obscura.shutil, "which", lambda name: "/opt/obscura/obscura")

    async def fake_exec(*cmd, **kwargs):
        seen_cmds.append(list(cmd))
        eval_idx = cmd.index("--eval")
        batch_urls = list(cmd[eval_idx + 2 :])
        payload = {
            "total_urls": len(batch_urls),
            "concurrency": 5,
            "total_time_ms": 120,
            "avg_time_ms": 60.0,
            "results": [
                {"url": u, "title": f"Title {u}", "eval": f"<html><body>{u}</body></html>", "time_ms": 60, "worker": 0}
                for u in batch_urls
            ],
        }
        return _FakeAsyncProcess(stdout=json.dumps(payload), returncode=0)

    monkeypatch.setattr(obscura.asyncio, "create_subprocess_exec", fake_exec)
    urls = [f"https://example.com/{i}" for i in range(5)]
    results = asyncio.run(obscura.scrape_with_obscura(urls, concurrency=5, timeout_sec=20, batch_size=2, stealth=True))

    assert len(seen_cmds) == 3
    assert seen_cmds[0] == [
        "/opt/obscura/obscura",
        "scrape",
        "--quiet",
        "--concurrency",
        "5",
        "--timeout",
        "20",
        "--format",
        "json",
        "--stealth",
        "--eval",
        "document.documentElement.outerHTML",
        "https://example.com/0",
        "https://example.com/1",
    ]
    assert len(results) == 5
    assert all(r["ok"] and r["error"] is None and r["url"] in r["html"] for r in results)
    assert [r["url"] for r in results] == urls


def test_scrape_with_obscura_partial_failure_and_missing_url(monkeypatch):
    monkeypatch.setattr(obscura.shutil, "which", lambda name: "/opt/obscura/obscura")
    payload = {
        "total_urls": 3,
        "concurrency": 10,
        "total_time_ms": 300,
        "avg_time_ms": 100.0,
        "results": [
            {"url": "https://ok.example/jobs", "title": "Jobs", "eval": RENDERED_HTML, "time_ms": 150, "worker": 0},
            {"url": "https://err.example/jobs", "error": "Network error: dns failed", "time_ms": 12},
        ],
    }

    async def fake_exec(*cmd, **kwargs):
        return _FakeAsyncProcess(stdout=json.dumps(payload), returncode=0)

    monkeypatch.setattr(obscura.asyncio, "create_subprocess_exec", fake_exec)
    urls = ["https://ok.example/jobs", "https://err.example/jobs", "https://missing.example/jobs"]
    results = asyncio.run(obscura.scrape_with_obscura(urls))

    assert results[0]["ok"] is True and results[0]["html"] == RENDERED_HTML and results[0]["title"] == "Jobs"
    assert results[1]["ok"] is False and "dns failed" in results[1]["error"] and results[1]["html"] is None
    assert results[2]["ok"] is False and "missing" in results[2]["error"]


def test_scrape_with_obscura_timeout_kills_process_and_continues_next_batch(monkeypatch):
    procs = []
    monkeypatch.setattr(obscura.shutil, "which", lambda name: "/opt/obscura/obscura")

    async def fake_exec(*cmd, **kwargs):
        eval_idx = cmd.index("--eval")
        batch_urls = list(cmd[eval_idx + 2 :])
        if "slow.example" in batch_urls[0]:
            proc = _FakeAsyncProcess(delay=5.0)
        else:
            payload = {"results": [{"url": batch_urls[0], "title": "Fast", "eval": RENDERED_HTML, "time_ms": 10, "worker": 0}]}
            proc = _FakeAsyncProcess(stdout=json.dumps(payload), returncode=0)
        procs.append(proc)
        return proc

    monkeypatch.setattr(obscura.asyncio, "create_subprocess_exec", fake_exec)
    results = asyncio.run(
        obscura.scrape_with_obscura(["https://slow.example/1", "https://fast.example/2"], timeout_sec=0.05, batch_size=1)
    )

    assert procs[0].killed is True
    assert results[0]["ok"] is False and "timed out" in results[0]["error"]
    assert results[1]["ok"] is True and results[1]["html"] == RENDERED_HTML


def test_scrape_with_obscura_missing_binary_returns_error_entries(monkeypatch):
    monkeypatch.setattr(obscura.shutil, "which", lambda name: None)

    async def should_not_run(*args, **kwargs):
        raise AssertionError("subprocess should not be invoked when binary is absent")

    monkeypatch.setattr(obscura.asyncio, "create_subprocess_exec", should_not_run)
    results = asyncio.run(obscura.scrape_with_obscura(["https://a.example", "https://b.example"]))

    assert len(results) == 2
    assert all(not r["ok"] and "not found" in r["error"] for r in results)


def test_http_get_text_wires_obscura_fallback_and_skips_api_and_tenant_lanes(monkeypatch):
    monkeypatch.delenv(obscura.ENV_FLAG, raising=False)
    monkeypatch.setattr(obscura.shutil, "which", lambda name: "/opt/obscura/obscura")
    rendered_calls = []

    def fake_run(cmd, **kwargs):
        rendered_calls.append(cmd[-1])
        if "broken-obscura.example" in cmd[-1]:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="crash")
        return subprocess.CompletedProcess(cmd, 0, stdout=RENDERED_HTML, stderr="")

    monkeypatch.setattr(obscura.subprocess, "run", fake_run)

    responses = {
        "https://startup.example/careers": _FakeResponse(SPA_NEXT),
        "https://broken-obscura.example/careers": _FakeResponse(SPA_ROOT),
        "https://ssr.example/careers": _FakeResponse(SSR_NEXT),
        "https://feed.example/sitemap.xml": _FakeResponse("<urlset></urlset>", content_type="application/xml"),
        "https://jobs.nvidia.com/careers": _FakeResponse(SPA_NEXT),
        "https://acme.wd1.myworkdayjobs.com/Ext": _FakeResponse(SPA_NEXT),
        "https://api.greenhouse.io/jobs": _FakeResponse('{"jobs": []}', content_type="application/json"),
    }

    class FakeSession:
        headers = {}

        def request(self, method, url, timeout=None, **kwargs):
            return responses[url]

    cfg = {**load_config("settings.json")["http"], "delay_seconds": {"default": 0, "myworkdayjobs.com": 0, "eightfold": 0}, "curl_lanes": []}
    http = Http(cfg, sleep=lambda s: None, platforms={"jobs.nvidia.com": "eightfold"})
    monkeypatch.setattr(http, "_session", lambda host=None: FakeSession())

    # SPA HTML triggers Tier 2 and returns rendered DOM
    assert http.get_text("https://startup.example/careers") == RENDERED_HTML
    # Failing Obscura degrades non-fatally to original Tier 1 HTML
    assert http.get_text("https://broken-obscura.example/careers") == SPA_ROOT
    # Populated SSR, XML, Eightfold, Workday, and JSON APIs never invoke Obscura
    assert http.get_text("https://ssr.example/careers") == SSR_NEXT
    assert http.get_text("https://feed.example/sitemap.xml") == "<urlset></urlset>"
    assert http.get_text("https://jobs.nvidia.com/careers") == SPA_NEXT
    assert http.get_text("https://acme.wd1.myworkdayjobs.com/Ext") == SPA_NEXT
    assert http.get("https://api.greenhouse.io/jobs") == {"jobs": []}

    assert rendered_calls == ["https://startup.example/careers", "https://broken-obscura.example/careers"]

    # Env flag disables fallback completely
    monkeypatch.setenv(obscura.ENV_FLAG, "false")
    assert http.get_text("https://startup.example/careers") == SPA_NEXT
    assert len(rendered_calls) == 2


def test_http_get_text_still_enforces_robots_before_obscura(monkeypatch):
    monkeypatch.setattr(obscura.shutil, "which", lambda name: "/opt/obscura/obscura")
    monkeypatch.setattr(obscura.subprocess, "run", lambda *a, **k: pytest.fail("obscura must not bypass robots.txt"))
    cfg = {**load_config("settings.json")["http"], "delay_seconds": {"default": 0}}
    http = Http(cfg, sleep=lambda s: None, obey_robots=True, robots={"blocked.example": "User-agent: *\nDisallow: /careers\n"})

    with pytest.raises(RobotsDenied):
        http.get_text("https://blocked.example/careers")
