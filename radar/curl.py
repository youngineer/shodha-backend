"""Sends requests with the system's own curl, for hosts that challenge the HTTP client of Python.

It is plain curl under its own name: no browser headers and no changed TLS settings. A challenge still ends the matter, see http.py.
"""
import re
import shutil
import subprocess
import tempfile
from functools import lru_cache
from io import BytesIO
from pathlib import Path

import requests

_REASONS = {6: "host name not found", 7: "could not connect", 28: "timed out", 35: "TLS failed", 60: "certificate not trusted"}


class CurlFailed(requests.RequestException):
    """curl got no complete answer. The message holds no address and nothing curl printed."""


@lru_cache(maxsize=1)
def problem():
    """Why curl cannot be used here, or an empty text."""
    advice = "so Workday is read with Python's own client, which Cloudflare often challenges. Install curl with HTTP/2 support."
    if not shutil.which("curl"):
        return f"curl is not installed, {advice}"
    try:
        about = subprocess.run(["curl", "--version"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired):
        return f"curl does not start, {advice}"
    return "" if re.search(r"^Features:.*\bHTTP2\b", about, re.M) else f"This curl has no HTTP/2, {advice}"


def _quoted(value):
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _answer(url, head, body):
    """curl writes one block of headers per redirect. The last one with a status belongs to the body."""
    blocks = [x for x in re.split(r"\r?\n\r?\n", head) if re.match(r"HTTP/[\d.]+ \d{3}\b", x)]
    if not blocks:
        raise CurlFailed("curl returned no status")
    block = blocks[-1].splitlines()
    response = requests.Response()
    response.status_code, response.url, response.raw = int(block[0].split()[1]), url, BytesIO(body)
    for line in block[1:]:
        name, _, value = line.partition(":")
        name, value = name.strip(), value.strip()
        response.headers[name] = f"{response.headers[name]}, {value}" if name in response.headers else value
    response.encoding = requests.utils.get_encoding_from_headers(response.headers)
    return response


class CurlSession:
    """Stands in for requests.Session, with a cookie jar of its own that close() deletes."""

    def __init__(self, headers=None):
        self.headers = dict(headers or {})
        self._folder = tempfile.TemporaryDirectory(prefix="radar-curl-")  # only this user can read it
        self._path = Path(self._folder.name)

    def close(self):
        self._folder.cleanup()

    def request(self, method, url, timeout, json=None, headers=None):
        ready = requests.Request(method, url, json=json, headers={**self.headers, **(headers or {})}).prepare()
        jar, head, config = self._path / "cookies", self._path / "head", self._path / "config"
        connect, read = timeout
        lines = [f"url = {_quoted(ready.url)}", *(f"header = {_quoted(f'{k}: {v}')}" for k, v in ready.headers.items() if k != "Content-Length")]
        config.write_text("\n".join(lines) + "\n", encoding="utf-8")
        head.write_bytes(b"")
        jar.touch()
        command = ["curl", "--disable", "--silent", "--globoff", "--http2", "--proto", "=https", "--location", "--max-redirs", "5",
                   "--connect-timeout", str(connect), "--max-time", str(connect + read),
                   "--cookie", str(jar), "--cookie-jar", str(jar), "--dump-header", str(head), "--config", str(config)]
        if method == "POST":
            command += ["--data-binary", "@-"]
        try:
            # In a process group of its own, so the first Ctrl+C lets this request finish.
            done = subprocess.run(command, input=ready.body or b"", capture_output=True, timeout=connect + read + 5, process_group=0)
        except subprocess.TimeoutExpired:
            raise CurlFailed("curl timed out") from None
        except OSError as exc:
            raise CurlFailed(f"curl did not start ({type(exc).__name__})") from None
        failed = CurlFailed(f"curl exit {done.returncode}" + (f" ({_REASONS[done.returncode]})" if done.returncode in _REASONS else ""))
        try:
            answer = _answer(ready.url, head.read_text(encoding="latin-1"), done.stdout)
        except CurlFailed:
            raise (failed if done.returncode else CurlFailed("curl returned no status")) from None
        # A refusal counts even when the connection broke after its headers. Half a page does not.
        if done.returncode and answer.status_code < 400:
            raise failed
        return answer
