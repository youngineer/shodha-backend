"""Workday is asked with the system's curl. A stand-in program on PATH plays curl, so nothing here touches the network."""
import json
import os
import shutil
import signal
import ssl
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
import requests

from radar import curl, local, pipeline
from radar.http import Challenged, FetchError, Http
from radar.storage import JsonStorage
from radar.util import load_config

HOST = "https://acme.wd1.myworkdayjobs.com"
JOBS = f"{HOST}/wday/cxs/acme/Ext/jobs"
OK = "HTTP/2 200 \r\ncontent-type: application/json\r\n\r\n"
CHALLENGE = "HTTP/2 429 \r\ncf-mitigated: challenge\r\nretry-after: 60\r\nset-cookie: __cf_bm=secret\r\ncontent-type: text/html; charset=UTF-8\r\n\r\n"
PROGRAM = """#!{python}
import json, os, sys, time
from pathlib import Path
here, args = Path({here!r}), sys.argv[1:]
if args == ["--version"]:
    sys.exit(print("curl 8.0\\nFeatures: " + (here / "features").read_text()))
after = lambda name: Path(args[args.index(name) + 1])
number = len(list(here.glob("call-*")))
reply = json.loads((here / "replies").read_text())
reply = reply[min(number, len(reply) - 1)]
body = sys.stdin.buffer.read().decode()
(here / f"call-{{number}}").write_text(json.dumps({{"args": args, "body": body, "config": after("--config").read_text(), "jar": str(after("--cookie")),
                                                  "cookies": after("--cookie").read_text(), "mode": after("--config").parent.stat().st_mode & 0o777}}))
time.sleep(reply.get("sleep", 0))
after("--cookie-jar").write_text("cookie of " + str(number))
after("--dump-header").write_text(reply.get("head", ""), newline="")
sys.stdout.write(reply.get("body", ""))
sys.exit(reply.get("exit", 0))
"""


@pytest.fixture
def fake(tmp_path, monkeypatch):
    """fake(reply, ...) sets the answers, the last one repeating. fake.calls() is what curl was given."""
    program = tmp_path / "curl"
    program.write_text(PROGRAM.format(python=sys.executable, here=str(tmp_path)))
    program.chmod(0o755)
    (tmp_path / "features").write_text("alt-svc HTTP2 SSL")
    monkeypatch.setenv("PATH", str(tmp_path))
    curl.problem.cache_clear()

    def replies(*answers):
        (tmp_path / "replies").write_text(json.dumps(answers))
    replies.calls = lambda: [json.loads(p.read_text()) for p in sorted(tmp_path.glob("call-*"))]
    replies.folder = tmp_path
    yield replies
    curl.problem.cache_clear()


@pytest.fixture
def http():
    client = Http(load_config("settings.json")["http"], sleep=lambda s: None)
    yield client
    client.close()


def test_json_comes_back_and_the_body_goes_through_stdin(fake, http):
    fake({"head": OK, "body": '{"total": 1, "name": "Zürich"}'})
    tricky = {"searchText": "it's \"$(id)\" `x`; é\n@file"}
    assert http.post(JOBS, json=tricky) == {"total": 1, "name": "Zürich"}
    call, = fake.calls()
    assert json.loads(call["body"]) == tricky
    assert "$(id)" not in " ".join(call["args"]) and "acme" not in " ".join(call["args"])
    assert call["args"][0] == "--disable" and "--http2" in call["args"] and call["mode"] == 0o700
    assert f'url = "{JOBS}"' in call["config"] and 'header = "Content-Type: application/json"' in call["config"]


def test_curl_keeps_its_own_name_and_tls(fake, http):
    fake({"head": OK, "body": "{}"})
    http.get(f"{HOST}/x")
    call, = fake.calls()
    given = (" ".join(call["args"]) + call["config"]).lower()
    assert not any(word in given for word in ("user-agent", "mozilla", "sec-", "--ciphers", "--tls", "--insecure"))
    assert "--data-binary" not in call["args"]


def test_odd_addresses_and_headers_stay_one_value(fake, http):
    fake({"head": OK, "body": "{}"})
    http.get(f'{HOST}/job/R&D "Lead" [x]\\é', headers={"X-Note": 'a "b" \\ c'})
    config = fake.calls()[0]["config"].splitlines()
    assert config[0].startswith('url = "') and '%22Lead%22' in config[0] and "%20" in config[0]
    assert 'header = "X-Note: a \\"b\\" \\\\ c"' in config
    assert len(config) == 3


def test_a_challenge_stops_the_employer_at_once(fake):
    seen = []
    http = Http(load_config("settings.json")["http"], sleep=lambda s: None, on_challenge=seen.append)
    fake({"head": CHALLENGE, "body": "<title>Just a moment...</title>"})
    with pytest.raises(Challenged) as caught:
        http.post(JOBS, json={})
    assert caught.value.status == 429 and caught.value.retry_after == 60 and seen == [caught.value]
    assert caught.value.evidence["headers"]["cf-mitigated"] == "challenge" and "secret" not in str(caught.value.evidence)
    with pytest.raises(FetchError):
        http.get(f"{HOST}/again")
    assert len(fake.calls()) == 1
    http.close()


def test_a_challenge_counts_when_the_connection_breaks_after_it(fake, http):
    fake({"head": CHALLENGE, "exit": 56})
    with pytest.raises(Challenged):
        http.get(f"{HOST}/x")
    assert len(fake.calls()) == 1


def test_a_challenge_with_403_counts_and_a_plain_403_does_not(fake, http):
    fake({"head": "HTTP/2 403 \r\nserver: cloudflare\r\n\r\n"}, {"head": CHALLENGE.replace("429", "403")})
    with pytest.raises(FetchError) as caught:
        http.get(f"{HOST}/x")
    assert caught.value.status == 403 and not isinstance(caught.value, Challenged) and not http.stopped(HOST)
    with pytest.raises(Challenged):
        http.get(f"{HOST}/x")


@pytest.mark.parametrize("code, words", [(28, "curl exit 28 (timed out)"), (6, "host name not found"), (92, "curl exit 92")])
def test_a_failed_curl_is_tried_again_and_then_reported(fake, http, code, words):
    fake({"exit": code, "head": OK, "body": '{"half'})
    with pytest.raises(FetchError, match="after 4 attempts") as caught:
        http.get(f"{HOST}/x")
    assert words in str(caught.value) and caught.value.status is None and len(fake.calls()) == 4
    fake({"head": OK, "body": '{"ok": 1}'})
    assert http.get(f"{HOST}/x") == {"ok": 1}


def test_a_curl_that_hangs_is_ended(fake, monkeypatch):
    real, limits = curl.subprocess.run, []
    monkeypatch.setattr(curl.subprocess, "run", lambda *a, timeout, **kw: limits.append(timeout) or real(*a, timeout=0.5, **kw))
    fake({"sleep": 30})
    session, start = curl.CurlSession(), time.monotonic()
    with pytest.raises(curl.CurlFailed, match="timed out"):
        session.request("GET", HOST, timeout=(10, 40))
    assert time.monotonic() - start < 5 and limits == [55]
    fake({"head": OK})
    monkeypatch.setattr(curl.subprocess, "run", real)
    session.request("GET", HOST, timeout=(10, 40))
    args = fake.calls()[-1]["args"]
    assert args[args.index("--connect-timeout") + 1] == "10" and args[args.index("--max-time") + 1] == "50"
    session.close()


def test_the_last_answer_counts_after_a_redirect(fake):
    fake({"head": "HTTP/2 302 \r\nlocation: /b\r\n\r\nHTTP/2 200 \r\nX-A: 1\r\nx-a: 2\r\n\r\ntrailer: x\r\n", "body": "hi"}, {"head": "", "body": "hi"})
    session = curl.CurlSession()
    reply = session.request("GET", HOST, timeout=(1, 1))
    assert (reply.status_code, reply.text, reply.headers["X-a"]) == (200, "hi", "1, 2")
    with pytest.raises(curl.CurlFailed, match="no status"):
        session.request("GET", HOST, timeout=(1, 1))
    session.close()


def test_each_employer_has_its_own_cookies_and_they_are_deleted(fake, http):
    fake({"head": OK, "body": "{}"})
    for host in (HOST, HOST, HOST.replace("acme", "other")):
        http.get(f"{host}/x")
    first, second, other = fake.calls()
    assert (first["cookies"], second["cookies"], other["cookies"]) == ("", "cookie of 0", "")
    assert first["jar"] == second["jar"] != other["jar"]
    http.close()
    assert not Path(first["jar"]).parent.exists() and not Path(other["jar"]).parent.exists()


@pytest.mark.parametrize("error", [KeyboardInterrupt, RuntimeError])
def test_cookies_are_deleted_when_a_run_breaks_off(fake, tmp_path, monkeypatch, error):
    fake({"head": OK, "body": "{}"})
    settings, storage = load_config("settings.json"), JsonStorage(tmp_path / "data", tmp_path / "cache")
    company = {"name": "Acme", "source": "workday", "tenant": "acme", "server": "wd1", "site": "Ext"}

    def broken(storage, company, http, *rest):
        http._request("GET", f"{HOST}/x", lambda r: r.json())
        assert Path(fake.calls()[-1]["jar"]).parent.exists()
        raise error
    monkeypatch.setattr(pipeline, "_run_company", broken)
    with pytest.raises(error):
        pipeline.fetch_companies(storage, [company], settings, None, {})
    with pytest.raises(error):
        local.read(storage, [company], settings, None, {}, {}, local.Session(), local.Screen(1, 4), pipeline.Tenants(storage, settings["workday"]), {})
    assert len(fake.calls()) == 2 and not any(Path(x["jar"]).parent.exists() for x in fake.calls())


def test_ctrl_c_lets_the_request_finish(fake):
    """A terminal sends Ctrl+C to the whole process group. curl is not in ours."""
    fake({"sleep": 0.5, "head": OK, "body": '{"ok": 1}'})
    stop, web = local.Session(), curl.CurlSession()
    groups = []

    def look():
        while not fake.calls():
            time.sleep(0.02)
        groups.extend(int(p.read_text().rsplit(")", 1)[1].split()[2]) for p in Path("/proc").glob("[0-9]*/stat")
                      if str(fake.folder / "curl").encode() in (p.parent / "cmdline").read_bytes())
        os.kill(os.getpid(), signal.SIGINT)
    if not Path("/proc/self/stat").exists():
        pytest.skip("needs /proc")
    thread = threading.Thread(target=look)
    with stop.listening():
        thread.start()
        assert web.request("GET", HOST, timeout=(1, 5)).json() == {"ok": 1}
    thread.join()
    assert stop.reason == "keyboard" and groups and os.getpgrp() not in groups
    web.close()


def test_other_hosts_keep_the_python_client(fake, http):
    assert isinstance(http._session("apply.example"), requests.Session)
    assert isinstance(http._session("wd3.myworkdaysite.com"), curl.CurlSession)


def test_without_a_fitting_curl_python_takes_over_and_says_so(fake, http):
    (fake.folder / "features").write_text("alt-svc SSL")
    assert "no HTTP/2" in curl.problem() and isinstance(http._session("acme.wd1.myworkdayjobs.com"), requests.Session)
    curl.problem.cache_clear()
    (fake.folder / "curl").unlink()
    assert "not installed" in curl.problem() and isinstance(http._session("b.wd1.myworkdayjobs.com"), requests.Session)


@pytest.mark.skipif(not shutil.which("curl") or not shutil.which("openssl") or bool(curl.problem()), reason="needs curl with HTTP/2 and openssl")
def test_the_real_curl_understands_every_option(tmp_path, monkeypatch):
    key, cert, seen = tmp_path / "key.pem", tmp_path / "cert.pem", []
    subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-days", "2", "-subj", "/CN=localhost",
                    "-addext", "subjectAltName=DNS:localhost", "-keyout", key, "-out", cert], check=True, capture_output=True)

    class Handler(BaseHTTPRequestHandler):
        def reply(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
            seen.append((self.command, self.path, body, self.headers))
            status = {"/moved": 302, "/refused": 429}.get(self.path, 200)
            self.send_response(status)
            for name, value in {"Set-Cookie": "a=1; Path=/", "Content-Type": "application/json", "Content-Length": "7", "Connection": "close",
                                **({"Location": "/there"} if status == 302 else {}), **({"cf-mitigated": "challenge"} if status == 429 else {})}.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(b'{"a":1}')
        do_GET = do_POST = reply
        log_message = lambda *_: None  # noqa: E731

    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    server = HTTPServer(("127.0.0.1", 0), Handler)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("CURL_CA_BUNDLE", str(cert))
    monkeypatch.setenv("NO_PROXY", "localhost")
    session, base = curl.CurlSession({"Accept": "application/json"}), f"https://localhost:{server.server_port}"
    try:
        tricky = {"searchText": "it's \"$(id)\" é\n@file"}
        assert session.request("POST", f"{base}/jobs", (5, 5), json=tricky).json() == {"a": 1}
        assert session.request("GET", f"{base}/moved", (5, 5)).status_code == 200
        assert session.request("GET", f"{base}/refused", (5, 5)).headers["CF-Mitigated"] == "challenge"
    finally:
        session.close()
        server.shutdown()
        server.server_close()
    assert [(x[0], x[1]) for x in seen] == [("POST", "/jobs"), ("GET", "/moved"), ("GET", "/there"), ("GET", "/refused")]
    assert json.loads(seen[0][2]) == tricky and seen[0][3]["Content-Type"] == "application/json"
    assert seen[0][3]["User-Agent"].startswith("curl/") and seen[0][3]["Cookie"] is None and seen[1][3]["Cookie"] == "a=1"
