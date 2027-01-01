"""HTTP with per-host pacing, timeouts and back-off."""
import random
import re
import threading
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

import requests

from . import curl, obscura
from .robots import Rules
from .util import redact

USER_AGENT = "Mozilla/5.0 (compatible; job-radar/1.0)"
_WAF_PAGE = re.compile(r"awsWafCookieDomainList|AwsWafIntegration|AwsWafCaptcha|token\.awswaf\.com", re.I)
RETRY_STATUS = {429, 500, 502, 503, 504}


SAME_PLATFORM = {"myworkdaysite.com": "myworkdayjobs.com"}  # both are Workday, which counts requests per caller


class FetchError(Exception):
    """A request failed. The message never contains secrets or query strings."""

    def __init__(self, message, status=None):
        super().__init__(redact(message))
        self.status = status


class LaneStopped(FetchError):
    """The host or platform answered with bot challenges, so we leave it alone for this run."""


class Challenged(LaneStopped):
    """One employer's host asked us to stop. `evidence` says what it answered, without cookies or tokens."""

    def __init__(self, message, status, host, retry_after, evidence):
        super().__init__(message, status)
        self.host, self.retry_after, self.evidence = host, retry_after, evidence


_SHOWN_HEADERS = ("x-amzn-waf-action", "allow", "x-cache", "cf-mitigated", "cf-ray", "server", "retry-after", "content-type", "content-length", "location", "x-wd-request-id")


def challenge(response):
    """Which bot check answered instead of the site, or an empty text.

    AWS WAF sends a CAPTCHA as HTTP 405 and a silent challenge as 202, both named in a header:
    https://docs.aws.amazon.com/waf/latest/developerguide/waf-captcha-and-challenge-actions.html
    """
    if response.headers.get("cf-mitigated") == "challenge":
        return "bot challenge"
    action = (response.headers.get("x-amzn-waf-action") or "").lower()
    if not action and response.status_code in (202, 405) and _WAF_PAGE.search(getattr(response, "text", "") or ""):
        action = "challenge" if response.status_code == 202 else "captcha"
    return f"AWS WAF bot challenge ({action})" if action in ("captcha", "challenge") else ""


def seconds_to_wait(value):
    """Retry-After is a number of seconds or a date. None when it is missing or unreadable."""
    value = (value or "").strip()
    if value.isdigit():
        return int(value)
    try:
        return max(0, int((parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds()))
    except (TypeError, ValueError):
        return None


def describe_refusal(response):
    """Status, telling headers and a little of the text. Only listed headers are copied, and Set-Cookie is not one of them."""
    headers = {k.lower(): str(v)[:80] for k, v in response.headers.items() if k.lower() in _SHOWN_HEADERS}
    text = re.sub(r"<(script|style)\b.*?(</\1\s*>|$)", " ", getattr(response, "text", "") or "", flags=re.I | re.S)
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]*>", " ", text)).strip()
    text = re.sub(r"[\w+/=.-]{24,}", "[removed]", text)  # anything long enough to be a token
    text = re.sub(r"\b\d{1,3}(?:\.\d{1,3}){3}\b|(?:[0-9a-f]{0,4}:){3,7}[0-9a-f]{0,4}", "[address]", text, flags=re.I)  # the page names the caller's IP, and CI logs are public
    return {"status": response.status_code, "headers": headers, "body": redact(text[:160])}


def _decode(response):
    # Without a charset, requests assumes Latin-1. These pages are UTF-8.
    if "charset" not in response.headers.get("Content-Type", "").lower():
        response.encoding = "utf-8"
    return response.text


def _is_non_html_content_type(content_type):
    media = (content_type or "").split(";", 1)[0].strip().lower()
    return bool(media) and media not in ("text/html", "application/xhtml+xml")


class RobotsDenied(FetchError):
    """The site's robots.txt does not allow this address. There is no way around it here on purpose."""


class Http:
    """Polite client. With obey_robots, every request is checked against the host's robots.txt first.

    A bot challenge (see challenge()) is never something to work around.
    On a shared host we wait, retry a little, then stop using it for the run. On a platform in `tenant_lanes` every employer
    has a host of its own: one refusal stops that host only, at once, and `on_challenge` is told. Requests to the platform still
    take turns. When several different employers in a row refuse, the whole platform is left alone for this run.
    Lanes in `curl_lanes` are asked with the system's curl, and their hosts must be in `tenant_lanes` too.
    `platforms` maps hosts to a lane, for platforms whose employers use domains of their own: {"jobs.nvidia.com": "eightfold"}.
    """

    def __init__(self, config, sleep=time.sleep, clock=time.monotonic, obey_robots=False, on_challenge=None, robots=None, platforms=None,
                 halted=lambda: False):
        self._obey_robots = obey_robots
        self.robots_text = dict(robots or {})  # {host: text}, kept by the caller between runs
        self._robots = {host: Rules(text) for host, text in self.robots_text.items()}
        self.on_challenge = on_challenge
        self._halted = halted  # asked before every request, so a run can end between two of them
        self.tenant_lanes = set(config.get("tenant_lanes", ()))
        self.tenant_limits = {"default": 4, **config.get("tenants_before_pause", {})}
        self.curl_lanes = set(config.get("curl_lanes", ()))
        self._curls = []
        self._obscura_config = dict(config.get("obscura") or {})
        self._obscura = obscura.ObscuraGuard(self._obscura_config)
        self.platforms = dict(platforms or {})
        self.rests = config.get("rest_between_employers", {})
        self._refused, self._in_a_row = {}, {}  # hosts that refused, and how many different ones in a row per lane
        self.challenge_wait = config["challenge_wait_seconds"]
        self.challenge_limit = config["challenges_before_stopping"]
        self._challenges = {}
        self.timeout = (config["timeout_connect"], config["timeout_read"])
        self.max_attempts = config["max_attempts"]
        self.delays = config["delay_seconds"]
        self.jitter = config.get("jitter", 0)  # each pause is up to this share longer, so requests do not come like clockwork
        self._sleep, self._clock = sleep, clock
        self._lock = threading.Lock()
        self._next_at = {}
        self._local = threading.local()

    def _lane(self, url):
        """Hosts sharing a platform share a lane: Workday limits per caller, not per tenant."""
        host = urlsplit(url).hostname or ""
        if host in self.platforms:
            return self.platforms[host], self.delays.get(self.platforms[host], self.delays["default"])
        for other, main in SAME_PLATFORM.items():
            if host.endswith(other) and main in self.delays:
                return main, self.delays[main]
        for suffix in self.delays:
            if suffix != "default" and (host == suffix or host.endswith("." + suffix)):
                return suffix, self.delays[suffix]
        rules = self._robots.get(host)
        return host, max(self.delays["default"], rules.crawl_delay if isinstance(rules, Rules) else 0)

    def lane(self, url):
        """Requests in the same lane must never overlap."""
        return self._lane(url)[0]

    def _limit(self, lane):
        return self.tenant_limits.get(lane, self.tenant_limits["default"])

    def rest(self, url):
        """Keep the platform quiet for a while before the next employer on it."""
        if seconds := self.rests.get(self.lane(url)):
            self._hold(url, seconds * (1 + random.uniform(0, self.jitter)))

    def stopped(self, url):
        lane, host = self._lane(url)[0], urlsplit(url).hostname
        return host in self._refused or len(self._in_a_row.get(lane, ())) >= self._limit(lane) or self._challenges.get(lane, 0) >= self.challenge_limit

    def _refuse(self, url, response, problem):
        """An employer's host said no. Remember it, tell the caller and give up on this host."""
        lane, host = self._lane(url)[0], urlsplit(url).hostname
        error = Challenged(f"{host}: {problem} (HTTP {response.status_code}), not asked again in this run", response.status_code, host,
                           seconds_to_wait(response.headers.get("Retry-After")), describe_refusal(response))
        with self._lock:
            self._refused[host] = error
            self._in_a_row.setdefault(lane, set()).add(host)
        if self.on_challenge:
            self.on_challenge(error)
        raise error

    def require_allowed(self, url):
        """Raise unless robots.txt allows this address. An unreadable robots.txt means "not now", never "yes"."""
        if not self._obey_robots:
            return
        parts = urlsplit(url)
        host = parts.hostname or ""
        if host not in self._robots:
            try:
                text = self._request("GET", f"{parts.scheme}://{parts.netloc}/robots.txt", _decode, headers={"Accept": "text/plain, */*;q=0.5"})
                self._robots[host], self.robots_text[host] = Rules(text), text
            except LaneStopped:
                raise
            except FetchError as exc:
                # 4xx means the site has no rules, except 429 (too fast) and 406 (we asked for the wrong format).
                missing = exc.status is not None and 400 <= exc.status < 500 and exc.status not in (406, 429)
                self._robots[host] = Rules() if missing else FetchError(f"{host}: robots.txt could not be read, so nothing was fetched", exc.status)
        rules = self._robots[host]
        if isinstance(rules, FetchError):
            raise rules
        if not rules.allows(url):
            raise RobotsDenied(f"{host}: robots.txt does not allow {parts.path}")

    def _wait_turn(self, url):
        lane, delay = self._lane(url)
        with self._lock:
            start = max(self._clock(), self._next_at.get(lane, 0))
            self._next_at[lane] = start + delay * (1 + random.uniform(0, self.jitter))
            wait = start - self._clock()
        if wait > 0:
            self._sleep(wait)

    def _hold(self, url, seconds):
        lane, _ = self._lane(url)
        with self._lock:
            self._next_at[lane] = max(self._next_at.get(lane, 0), self._clock() + seconds)

    def _session(self, host=None):
        """One ordinary session per employer on tenant platforms, and one per thread for the rest."""
        sessions = self._local.__dict__.setdefault("sessions", {})
        if host not in sessions:
            if host and self.lane(f"https://{host}") in self.curl_lanes and not curl.problem():
                sessions[host] = curl.CurlSession({"Accept": "application/json"})
                self._curls.append(sessions[host])
            else:
                sessions[host] = requests.Session()
                sessions[host].headers.update({"User-Agent": USER_AGENT, "Accept": "application/json"})
        return sessions[host]

    def close(self):
        """Delete the cookies of this run."""
        for session in self._curls:
            session.close()

    def request_json(self, method, url, **kwargs):
        self.require_allowed(url)
        return self._request(method, url, lambda r: r.json(), **kwargs)

    def _maybe_render_html(self, url, text, content_type):
        if self._halted() or _is_non_html_content_type(content_type):
            return text
        if self.lane(url) in self.tenant_lanes:
            return text
        if not obscura.is_enabled(self._obscura_config) or not obscura.needs_js_fallback(text):
            return text
        rendered = self._obscura.render_html(url)
        return rendered if rendered and rendered.strip() else text

    def get_text(self, url, headers=None):
        """A web page or XML file."""
        self.require_allowed(url)
        text, content_type = self._request(
            "GET",
            url,
            lambda r: (_decode(r), r.headers.get("Content-Type", "")),
            headers={"Accept": "text/html, application/xml;q=0.9, */*;q=0.5", **(headers or {})},
        )
        return self._maybe_render_html(url, text, content_type)

    def _request(self, method, url, read, **kwargs):
        where = f"{method} {urlsplit(url).hostname}{urlsplit(url).path}"
        lane, _ = self._lane(url)
        host = urlsplit(url).hostname
        tenant = lane in self.tenant_lanes
        for attempt in range(1, self.max_attempts + 1):
            if host in self._refused:
                raise LaneStopped(f"{host}: left alone for this run after a bot challenge", 429)
            if self.stopped(url):
                raise LaneStopped(f"{lane}: paused for this run, {f'{self._limit(lane)} employers in a row' if tenant else 'it'} answered with bot challenges", 429)
            self._wait_turn(url)
            if self._halted():
                raise LaneStopped("stopped before the next request")
            status, retry_after = None, None
            try:
                response = (self._session(host) if tenant else self._session()).request(method, url, timeout=self.timeout, **kwargs)
                status = response.status_code
                if status == 200:
                    data = read(response)
                    with self._lock:
                        self._challenges[lane] = 0
                        if not url.endswith("/robots.txt"):  # it is often served even where the jobs are not
                            self._in_a_row.pop(lane, None)
                    return data
                challenged = challenge(response)
                if tenant and (status == 429 or challenged):
                    self._refuse(url, response, challenged or "too many requests")
                if challenged:
                    with self._lock:
                        self._challenges[lane] = self._challenges.get(lane, 0) + 1
                        count = self._challenges[lane]
                    self._hold(url, self.challenge_wait * min(count, 4))
                    problem = challenged
                    continue
                retry_after = response.headers.get("Retry-After")
                problem = f"HTTP {status}"
            except ValueError:
                raise FetchError(f"{where}: response was not JSON", status) from None
            except curl.CurlFailed as exc:
                problem = str(exc)
            except requests.RequestException as exc:
                problem = type(exc).__name__
            if status is not None and status not in RETRY_STATUS:
                raise FetchError(f"{where}: {problem}", status)
            if attempt < self.max_attempts:
                base = 5 if status == 429 else 2
                pause = base * 2 ** (attempt - 1) + random.uniform(0, 1)
                if retry_after and retry_after.isdigit():
                    pause = max(pause, min(int(retry_after), 120))
                self._hold(url, pause)
        raise FetchError(f"{where}: {problem} after {self.max_attempts} attempts", status)

    def get(self, url, **kwargs):
        return self.request_json("GET", url, **kwargs)

    def post(self, url, **kwargs):
        return self.request_json("POST", url, **kwargs)
