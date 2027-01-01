"""Optional Tier 2 JS-rendering fallback backed by Obscura.

Single-URL calls from synchronous scrapers invoke `obscura fetch --quiet --dump html`
through `render_html()`, guarded by a concurrency semaphore and a per-host consecutive
failure circuit breaker. Batch callers can use the async `scrape_with_obscura(urls)`
helper, which chunks URLs across `obscura scrape --quiet --format json` subprocesses.

All failures (missing binary, timeout, non-zero exit, malformed JSON, per-URL error)
are strictly non-fatal so the overall scraping pipeline never aborts.
"""
import asyncio
import json
import logging
import math
import os
import re
import shutil
import subprocess
import threading
from urllib.parse import urlsplit

from .util import redact

logger = logging.getLogger(__name__)

ENV_FLAG = "RADAR_OBSCURA_FALLBACK"
DEFAULT_MAX_CONCURRENCY = 4
DEFAULT_TIMEOUT_SEC = 30
DEFAULT_BATCH_SIZE = 40
DEFAULT_FAILURES_BEFORE_STOPPING_HOST = 3

_FALSE_VALUES = {"0", "false", "no", "off"}
_TRUE_VALUES = {"1", "true", "yes", "on"}

_XML_START = re.compile(r"^\s*(?:<\?xml\b|<(?:urlset|sitemapindex|rss|feed)\b)", re.I)
_BODY = re.compile(r"<body\b[^>]*>(.*?)</body\s*>", re.I | re.S)
_NON_VISIBLE = re.compile(r"<(script|style|noscript|svg|template)\b.*?(?:</\1\s*>|$)|<!--.*?-->", re.I | re.S)
_TAG = re.compile(r"<[^>]+>")
_SPA_MARKER = re.compile(
    r"""(?:\bid\s*=\s*["'](?:__next|__nuxt|root|app)["']|\bdata-reactroot\b|/_next/static/)""",
    re.I,
)
_JS_REQUIRED = re.compile(
    r"(?:enable javascript|javascript is required|javascript must be enabled|"
    r"turn on javascript|requires javascript|doesn['’]t work properly without javascript|"
    r"please enable js\b)",
    re.I,
)


def binary_path():
    """Absolute path to the `obscura` executable on PATH, or None."""
    return shutil.which("obscura")


def is_enabled(config=None):
    """Whether the Obscura Tier 2 fallback should run.

    Defaults to enabled when `obscura` is available on PATH. Can be explicitly toggled
    via `RADAR_OBSCURA_FALLBACK` (env) or `config["enabled"]`. Cleanly returns False
    when the binary is absent.
    """
    env = (os.environ.get(ENV_FLAG) or "").strip().lower()
    if env in _FALSE_VALUES:
        return False
    if env in _TRUE_VALUES:
        return bool(binary_path())
    if config is not None and not config.get("enabled", True):
        return False
    return bool(binary_path())


def needs_js_fallback(html):
    """Return True when an HTML document looks like an unrendered SPA shell.

    XML/RSS/Atom documents, non-HTML text, and populated SSR pages (including Next.js
    SSR pages that already carry body content) return False.
    """
    if not html or not isinstance(html, str):
        return False
    stripped = html.lstrip()
    if not stripped or "<" not in stripped or _XML_START.match(stripped):
        return False

    body_match = _BODY.search(html)
    region = body_match.group(1) if body_match else html
    visible = _TAG.sub(" ", _NON_VISIBLE.sub(" ", region))
    visible_len = len(re.sub(r"\s+", " ", visible).strip())

    if visible_len < 80:
        return True
    if visible_len < 300 and _SPA_MARKER.search(html):
        return True
    if visible_len < 500 and _JS_REQUIRED.search(html):
        return True
    return False


class ObscuraGuard:
    """Bounds concurrent `obscura fetch` calls and trips per-host after repeated failures."""

    def __init__(self, config=None):
        cfg = config or {}
        self.max_concurrency = max(1, int(cfg.get("max_concurrency", DEFAULT_MAX_CONCURRENCY)))
        self.timeout_sec = cfg.get("timeout_sec", DEFAULT_TIMEOUT_SEC)
        self.stealth = bool(cfg.get("stealth", True))
        self.max_failures = max(1, int(cfg.get("failures_before_stopping_host", DEFAULT_FAILURES_BEFORE_STOPPING_HOST)))
        self.semaphore = threading.Semaphore(self.max_concurrency)
        self._lock = threading.Lock()
        self._failures = {}

    def tripped(self, host):
        if not host:
            return False
        with self._lock:
            return self._failures.get(host, 0) >= self.max_failures

    def record_success(self, host):
        if not host:
            return
        with self._lock:
            self._failures.pop(host, None)

    def record_failure(self, host):
        if not host:
            return 0, False
        with self._lock:
            count = self._failures.get(host, 0) + 1
            self._failures[host] = count
            return count, count == self.max_failures

    def render_html(self, url, timeout_sec=None, stealth=None):
        return render_html(
            url,
            timeout_sec=self.timeout_sec if timeout_sec is None else timeout_sec,
            stealth=self.stealth if stealth is None else stealth,
            guard=self,
        )


_DEFAULT_GUARD = ObscuraGuard()


def reset_guard(config=None):
    """Replace the module-level default guard (useful for configuration and tests)."""
    global _DEFAULT_GUARD
    _DEFAULT_GUARD = ObscuraGuard(config)
    return _DEFAULT_GUARD


def _subprocess_grace(timeout_sec):
    return timeout_sec + min(10.0, max(0.5, float(timeout_sec)))


def render_html(url, timeout_sec=DEFAULT_TIMEOUT_SEC, stealth=True, guard=None):
    """Render a single URL synchronously via `obscura fetch --quiet --dump html`.

    Returns rendered HTML on success, or None on any failure (missing binary, circuit
    breaker tripped, timeout, non-zero exit, or empty output).
    """
    active_guard = guard or _DEFAULT_GUARD
    host = (urlsplit(url).hostname or "").lower()
    if active_guard.tripped(host):
        return None

    binary = binary_path()
    if not binary:
        logger.warning("Obscura binary not found on PATH; skipping JS fallback for %s", redact(url))
        return None

    cmd = [binary, "fetch", "--quiet", "--dump", "html", "--timeout", str(max(1, int(math.ceil(timeout_sec))))]
    if stealth:
        cmd.append("--stealth")
    cmd.append(url)

    def _fail(reason):
        count, newly_tripped = active_guard.record_failure(host)
        logger.warning("Obscura fetch failed for %s: %s", redact(url), redact(reason))
        if newly_tripped:
            logger.warning("Obscura circuit breaker tripped for %s after %d consecutive failures", host, count)
        return None

    with active_guard.semaphore:
        try:
            done = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=_subprocess_grace(timeout_sec),
                process_group=0,
            )
        except subprocess.TimeoutExpired:
            return _fail(f"timed out after {timeout_sec}s")
        except FileNotFoundError:
            logger.warning("Obscura binary not found while starting fetch for %s", redact(url))
            return None
        except OSError as exc:
            return _fail(f"failed to start ({type(exc).__name__})")

    if done.returncode != 0:
        detail = (done.stderr or done.stdout or "").strip().splitlines()
        return _fail(f"exit {done.returncode}" + (f": {detail[0]}" if detail else ""))

    html = done.stdout or ""
    if not html.strip():
        return _fail("empty HTML output")

    active_guard.record_success(host)
    return html


def _error_entry(url, message, time_ms=None):
    return {"url": url, "ok": False, "html": None, "title": None, "time_ms": time_ms, "error": redact(message)}


def _parse_scrape_output(batch, stdout, returncode, stderr):
    """Map Obscura v0.3.0 `scrape --format json` output back to `batch` in order.

    Verified v0.3.0 schema:
      {"total_urls": N, "concurrency": C, "total_time_ms": T, "avg_time_ms": A,
       "results": [{"url": ..., "title": ..., "eval": ..., "time_ms": ..., "worker": ...}
                   | {"url": ..., "error": ..., "time_ms": ...}]}
    """
    payload = None
    text = (stdout or "").strip()
    if text:
        try:
            payload = json.loads(text)
        except ValueError:
            payload = None

    items = None
    if isinstance(payload, dict) and isinstance(payload.get("results"), list):
        items = payload["results"]
    elif isinstance(payload, list):
        items = payload

    if items is None:
        detail = (stderr or "").strip().splitlines()
        if returncode != 0:
            reason = f"obscura exited with code {returncode}" + (f": {detail[0]}" if detail else "")
        else:
            reason = "obscura returned invalid JSON output"
        logger.warning("Obscura batch failed (%d URLs): %s", len(batch), redact(reason))
        return [_error_entry(url, reason) for url in batch]

    by_url = {}
    for item in items:
        if isinstance(item, dict) and isinstance(item.get("url"), str):
            by_url.setdefault(item["url"], []).append(item)

    results = []
    for url in batch:
        queue = by_url.get(url)
        if not queue:
            results.append(_error_entry(url, "missing from obscura output"))
            continue
        item = queue.pop(0)
        time_ms = item.get("time_ms")
        if item.get("error"):
            results.append(_error_entry(url, str(item["error"]), time_ms=time_ms))
            continue
        evaluated = item.get("eval")
        if isinstance(evaluated, str) and evaluated.strip():
            results.append({
                "url": url,
                "ok": True,
                "html": evaluated,
                "title": item.get("title"),
                "time_ms": time_ms,
                "error": None,
            })
        else:
            results.append(_error_entry(url, "empty eval result from obscura", time_ms=time_ms))
    return results


async def scrape_with_obscura(urls, concurrency=10, timeout_sec=DEFAULT_TIMEOUT_SEC, batch_size=DEFAULT_BATCH_SIZE, stealth=True):
    """Render URLs in CLI-arg batches using `obscura scrape --quiet --format json`.

    Returns a list of dicts aligned 1:1 with `urls`:
      {"url", "ok", "html", "title", "time_ms", "error"}
    Never raises on missing binary, timeouts, or subprocess/URL failures.
    """
    url_list = list(urls)
    if not url_list:
        return []

    binary = binary_path()
    if not binary:
        logger.warning("Obscura binary not found on PATH; skipping batch of %d URLs", len(url_list))
        return [_error_entry(url, "obscura binary not found") for url in url_list]

    step = max(1, int(batch_size))
    workers = max(1, int(concurrency))
    cli_timeout = str(max(1, int(math.ceil(timeout_sec))))
    all_results = []

    for start in range(0, len(url_list), step):
        batch = url_list[start : start + step]
        cmd = [
            binary,
            "scrape",
            "--quiet",
            "--concurrency",
            str(workers),
            "--timeout",
            cli_timeout,
            "--format",
            "json",
        ]
        if stealth:
            cmd.append("--stealth")
        cmd.extend(["--eval", "document.documentElement.outerHTML", *batch])

        waves = max(1, math.ceil(len(batch) / workers))
        batch_timeout = float(timeout_sec) * waves + min(15.0, max(0.5, float(timeout_sec) * 0.5))

        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except FileNotFoundError:
            logger.warning("Obscura binary not found while starting batch")
            all_results.extend(_error_entry(url, "obscura binary not found") for url in batch)
            continue
        except OSError as exc:
            reason = f"obscura failed to start ({type(exc).__name__})"
            logger.warning("Obscura batch start error: %s", redact(reason))
            all_results.extend(_error_entry(url, reason) for url in batch)
            continue

        try:
            stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=batch_timeout)
        except asyncio.TimeoutError:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            try:
                await proc.wait()
            except Exception:
                pass
            reason = f"obscura batch timed out after {batch_timeout:.1f}s"
            logger.warning("Obscura batch timeout (%d URLs): %s", len(batch), reason)
            all_results.extend(_error_entry(url, reason) for url in batch)
            continue

        stdout = stdout_b.decode("utf-8", errors="replace") if stdout_b else ""
        stderr = stderr_b.decode("utf-8", errors="replace") if stderr_b else ""
        all_results.extend(_parse_scrape_output(batch, stdout, proc.returncode, stderr))

    return all_results
