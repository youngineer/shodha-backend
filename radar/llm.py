"""Gemini, inside the free limits of each model.

Two models with separate allowances: "jobs" reads postings in batches, "overview" writes the market overview. Limits are in
config/settings.json. Every request is counted before it is sent, so a crash can only over-count, and the counters are
saved because the daily limit spans several runs.
"""
import json
import re
import time
from collections import deque
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import requests

from .util import redact, secret

URL = "https://generativelanguage.googleapis.com/v1beta/models/{}:generateContent"
GATEWAY_URL = "https://gateway.ai.cloudflare.com/v1/{account}/{gateway}/google-ai-studio/v1beta/models/{model}:generateContent"
GATEWAY_FALLBACK_STATUSES = (401, 403, 404, 500, 502, 503, 504)


class LlmError(Exception):
    """A request failed. `limited` means the model's allowance is used up for now."""

    def __init__(self, message, limited=False):
        super().__init__(redact(message))
        self.limited = limited


def quota_day(now=None):
    """Google resets the daily limits at midnight Pacific time."""
    return (now or datetime.now(ZoneInfo("UTC"))).astimezone(ZoneInfo("America/Los_Angeles")).date().isoformat()


def tokens(text):
    """A cautious guess: real text is closer to 4 characters a token."""
    return len(text) // 3 + 1


class Gemini:
    def __init__(self, config, storage, timeout, post=requests.post, sleep=time.sleep, clock=time.monotonic, today=quota_day):
        self.key, self.config, self.storage, self.timeout = secret("GEMINI_API_KEY"), config, storage, timeout
        self.account_id, self.gateway_id, self.gateway_token = secret("CLOUDFLARE_ACCOUNT_ID"), secret("CF_AI_GATEWAY_ID"), secret("CF_AI_GATEWAY_TOKEN")
        self.cache_ttl = secret("CF_AI_GATEWAY_CACHE_TTL") or "3600"
        self._post, self._sleep, self._clock, self._today = post, sleep, clock, today
        self._recent = {}  # model: requests of the last minute as (time, tokens)
        self.sent, self.peak = {}, {}  # this run, by model
        self.usage = storage.load_doc("llm_usage") if self.key else {}

    @property
    def uses_gateway(self):
        return bool(self.account_id and self.gateway_id)

    def _direct(self, model):
        return URL.format(model), {"x-goog-api-key": self.key}

    def _gateway(self, model):
        headers = {"x-goog-api-key": self.key}
        if self.gateway_token:
            headers["cf-aig-authorization"] = f"Bearer {self.gateway_token}"
        if self.cache_ttl and self.cache_ttl != "0":
            headers["cf-aig-cache-ttl"] = self.cache_ttl
        return GATEWAY_URL.format(account=self.account_id, gateway=self.gateway_id, model=model), headers

    def _send(self, model, body):
        """Send via Cloudflare AI Gateway when configured, falling back to direct Google AI Studio on gateway errors."""
        if not self.uses_gateway:
            url, headers = self._direct(model)
            return self._post(url, timeout=self.timeout, headers=headers, json=body)
        gw_url, gw_headers = self._gateway(model)
        try:
            response = self._post(gw_url, timeout=self.timeout, headers=gw_headers, json=body)
        except requests.RequestException:
            url, headers = self._direct(model)
            return self._post(url, timeout=self.timeout, headers=headers, json=body)
        if response.status_code in GATEWAY_FALLBACK_STATUSES:
            url, headers = self._direct(model)
            try:
                return self._post(url, timeout=self.timeout, headers=headers, json=body)
            except requests.RequestException:
                return response
        return response

    def name(self, role):
        return self.config[role]["model"]

    def used_today(self, role):
        return self.usage.get(self._today(), {}).get(self.name(role), 0)

    def left_today(self, role):
        """Requests all runs together may still send today with a model."""
        if self.usage.get("blocked", {}).get(self.name(role)) == self._today():
            return 0
        return max(0, self.config[role]["requests_per_day"] - self.used_today(role))

    def left(self, role):
        """Requests this run may still send with a model."""
        return max(0, min(self.left_today(role), self.config[role]["requests_per_run"] - self.sent.get(self.name(role), 0)))

    def _count(self, role):
        day, model = self._today(), self.name(role)
        self.usage.setdefault(day, {})[model] = self.used_today(role) + 1
        oldest = (datetime.fromisoformat(day) - timedelta(days=30)).date().isoformat()
        self.usage = {k: v for k, v in self.usage.items() if k == "blocked" or k >= oldest}
        self.storage.save_doc("llm_usage", self.usage)
        self.sent[model] = self.sent.get(model, 0) + 1

    def _wait_turn(self, role, size):
        """Keep under the requests and tokens allowed in any 60 seconds."""
        limits, recent = self.config[role], self._recent.setdefault(self.name(role), deque())
        while True:
            now = self._clock()
            while recent and now - recent[0][0] >= 60:
                recent.popleft()
            gap = (recent[-1][0] + 60 / limits["requests_per_minute"] - now) if recent else 0
            if recent and sum(t for _, t in recent) + size > limits["tokens_per_minute"]:
                gap = max(gap, recent[0][0] + 60 - now)
            if gap <= 0:
                break
            self._sleep(gap)
        recent.append((now, size))
        self.peak[self.name(role)] = max(self.peak.get(self.name(role), 0), len(recent))

    def ask(self, role, prompt, schema, max_output=8192):
        """One JSON answer. Raises LlmError. Retries only as often as the settings allow for this model."""
        if not self.key:
            raise LlmError("GEMINI_API_KEY is not set")
        limits, model = self.config[role], self.name(role)
        body = {"contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": {"responseMimeType": "application/json", "responseJsonSchema": schema, "maxOutputTokens": max_output,
                                     "thinkingConfig": {"thinkingLevel": limits["thinking"]}}}
        problem = "no request sent"
        for attempt in range(limits["attempts"]):
            if self.left(role) <= 0:
                raise LlmError(f"{model}: allowance used up ({self.used_today(role)} today)", limited=True)
            self._wait_turn(role, tokens(prompt) + max_output // 4)
            self._count(role)
            try:
                response = self._send(model, body)
            except requests.RequestException as exc:
                problem = type(exc).__name__
                continue
            if response.status_code == 200:
                try:
                    answer = response.json()["candidates"][0]
                    return json.loads("".join(p.get("text", "") for p in answer["content"]["parts"] if not p.get("thought")))
                except (ValueError, KeyError, IndexError, TypeError):
                    problem = "the answer was not complete JSON"
                    continue
            text = response.text[:2000]
            message = re.search(r'"message":\s*"([^"]{0,160})', text)
            problem = f"HTTP {response.status_code}" + (f" {message[1]}" if message else "")
            if response.status_code == 429:
                if re.search(r"per ?day", text, re.I):
                    self.usage.setdefault("blocked", {})[model] = self._today()
                    self.storage.save_doc("llm_usage", self.usage)
                    raise LlmError(f"{model}: daily limit reached", limited=True)
                if attempt + 1 == limits["attempts"]:
                    raise LlmError(f"{model}: {problem}", limited=True)
                asked = re.search(r'"retryDelay":\s*"(\d+)', text)
                self._sleep(max(15 * 2 ** attempt, min(int(asked[1]), 90) if asked else 0))
            elif response.status_code < 500:
                break  # a bad request stays bad
            elif attempt + 1 < limits["attempts"]:
                self._sleep(10 * 2 ** attempt)
        raise LlmError(f"{model}: {problem}")

    def report(self):
        """What was used, in words for the log and the health page."""
        return "; ".join(f"{self.name(role)}: requests this run {self.sent.get(self.name(role), 0)}, at most {self.peak.get(self.name(role), 0)} in a minute "
                         f"(limit {self.config[role]['requests_per_minute']}), {self.used_today(role)} of {self.config[role]['requests_per_day']} today"
                         for role in ("jobs", "overview"))
