"""HTTP with per-host pacing, timeouts and back-off."""
import random
import threading
import time
from urllib.parse import urlsplit

import requests

from .robots import Rules
from .util import redact

USER_AGENT = "Mozilla/5.0 (compatible; job-radar/1.0)"
RETRY_STATUS = {429, 500, 502, 503, 504}


SAME_PLATFORM = {"myworkdaysite.com": "myworkdayjobs.com"}  # both are Workday, which counts requests per caller


class FetchError(Exception):
    """A request failed. The message never contains secrets or query strings."""

    def __init__(self, message, status=None):
        super().__init__(redact(message))
        self.status = status


class LaneStopped(FetchError):
    """The platform keeps answering with bot challenges, so we leave it alone for this run."""


def _decode(response):
    # Without a charset, requests assumes Latin-1. These pages are UTF-8.
    if "charset" not in response.headers.get("Content-Type", "").lower():
        response.encoding = "utf-8"
    return response.text


class RobotsDenied(FetchError):
    """The site's robots.txt does not allow this address. There is no way around it here on purpose."""


class Http:
    """Polite client. With obey_robots, every request is checked against the host's robots.txt first.

    A bot challenge (Cloudflare's cf-mitigated header) is treated as "slow down", never as
    something to work around: wait, retry a little, then stop using that platform for the run.
    """

    def __init__(self, config, sleep=time.sleep, clock=time.monotonic, obey_robots=False):
        self._obey_robots, self._robots = obey_robots, {}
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

    def stopped(self, url):
        return self._challenges.get(self._lane(url)[0], 0) >= self.challenge_limit

    def require_allowed(self, url):
        """Raise unless robots.txt allows this address. An unreadable robots.txt means "not now", never "yes"."""
        if not self._obey_robots:
            return
        parts = urlsplit(url)
        host = parts.hostname or ""
        if host not in self._robots:
            try:
                self._robots[host] = Rules(self._request("GET", f"{parts.scheme}://{parts.netloc}/robots.txt", _decode,
                                                    headers={"Accept": "text/plain, */*;q=0.5"}))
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

    def _session(self):
        if not hasattr(self._local, "session"):
            self._local.session = requests.Session()
            self._local.session.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json"})
        return self._local.session

    def request_json(self, method, url, **kwargs):
        self.require_allowed(url)
        return self._request(method, url, lambda r: r.json(), **kwargs)

    def get_text(self, url):
        """A web page or XML file."""
        self.require_allowed(url)
        return self._request("GET", url, _decode, headers={"Accept": "text/html, application/xml;q=0.9, */*;q=0.5"})

    def _request(self, method, url, read, **kwargs):
        where = f"{method} {urlsplit(url).hostname}{urlsplit(url).path}"
        lane, _ = self._lane(url)
        for attempt in range(1, self.max_attempts + 1):
            if self.stopped(url):
                raise LaneStopped(f"{lane}: paused for this run after repeated bot challenges", 429)
            self._wait_turn(url)
            status, retry_after = None, None
            try:
                response = self._session().request(method, url, timeout=self.timeout, **kwargs)
                status = response.status_code
                if status == 200:
                    data = read(response)
                    with self._lock:
                        self._challenges[lane] = 0
                    return data
                if response.headers.get("cf-mitigated") == "challenge":
                    with self._lock:
                        self._challenges[lane] = self._challenges.get(lane, 0) + 1
                        count = self._challenges[lane]
                    self._hold(url, self.challenge_wait * min(count, 4))
                    problem = "bot challenge"
                    continue
                retry_after = response.headers.get("Retry-After")
                problem = f"HTTP {status}"
            except ValueError:
                raise FetchError(f"{where}: response was not JSON", status) from None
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
