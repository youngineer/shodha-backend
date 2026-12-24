"""HTTP with per-host pacing, timeouts and back-off."""
import random
import threading
import time
from urllib.parse import urlsplit

import requests

from .util import redact

USER_AGENT = "Mozilla/5.0 (compatible; job-radar/1.0)"
RETRY_STATUS = {429, 500, 502, 503, 504}


class FetchError(Exception):
    """A request failed. The message never contains secrets or query strings."""

    def __init__(self, message, status=None):
        super().__init__(redact(message))
        self.status = status


class LaneStopped(FetchError):
    """The platform keeps answering with bot challenges, so we leave it alone for this run."""


class Http:
    """Polite client.

    A bot challenge (Cloudflare's cf-mitigated header) is treated as "slow down", never as
    something to work around: wait, retry a little, then stop using that platform for the run.
    """

    def __init__(self, config, sleep=time.sleep, clock=time.monotonic):
        self.challenge_wait = config["challenge_wait_seconds"]
        self.challenge_limit = config["challenges_before_stopping"]
        self._challenges = {}
        self.timeout = (config["timeout_connect"], config["timeout_read"])
        self.max_attempts = config["max_attempts"]
        self.delays = config["delay_seconds"]
        self._sleep, self._clock = sleep, clock
        self._lock = threading.Lock()
        self._next_at = {}
        self._local = threading.local()

    def _lane(self, url):
        """Hosts sharing a platform share a lane: Workday limits per caller, not per tenant."""
        host = urlsplit(url).hostname or ""
        for suffix in self.delays:
            if suffix != "default" and (host == suffix or host.endswith("." + suffix)):
                return suffix, self.delays[suffix]
        return host, self.delays["default"]

    def stopped(self, url):
        return self._challenges.get(self._lane(url)[0], 0) >= self.challenge_limit

    def _wait_turn(self, url):
        lane, delay = self._lane(url)
        with self._lock:
            start = max(self._clock(), self._next_at.get(lane, 0))
            self._next_at[lane] = start + delay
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
                    data = response.json()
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
