"""JSearch on RapidAPI. Optional, once a day, behind a hard request counter."""
from datetime import date, datetime, timedelta, timezone

import requests

from ..dedupe import UNKNOWN_EMPLOYER
from ..geo import country_name
from ..pay import make, period_of
from ..util import html_to_text, redact

HOST = "jsearch.p.rapidapi.com"
URL = f"https://{HOST}/search-v2"
WINDOW_DAYS = 31


class QuotaReached(Exception):
    pass


class Quota:
    """Counts every request that leaves this machine, including failures and retries.

    The monthly cap applies to any rolling 31 days, because RapidAPI's billing month starts on
    the subscription date and not on the 1st. save() runs before the request is sent, so a
    crash can only over-count.
    """

    def __init__(self, state, daily_cap, monthly_cap, stop_at, save, today=None):
        self.state = state
        self.state.setdefault("requests_by_day", {})
        self.daily_cap, self.monthly_cap, self.stop_at = daily_cap, monthly_cap, stop_at
        self._save = save
        self.today = today or datetime.now(timezone.utc).date()

    def used_today(self):
        return self.state["requests_by_day"].get(self.today.isoformat(), 0)

    def used_in_window(self):
        first = self.today - timedelta(days=WINDOW_DAYS - 1)
        return sum(n for day, n in self.state["requests_by_day"].items() if date.fromisoformat(day) >= first)

    def blocked_reason(self):
        until = self.state.get("exhausted_until")
        if until and self.today.isoformat() < until:
            return f"RapidAPI quota used up, waiting until {until}"
        if self.used_today() >= self.daily_cap:
            return f"daily cap of {self.daily_cap} reached"
        if self.used_in_window() >= self.monthly_cap:
            return f"monthly cap of {self.monthly_cap} reached"
        return None

    def spend(self):
        reason = self.blocked_reason()
        if reason:
            raise QuotaReached(reason)
        days = self.state["requests_by_day"]
        days[self.today.isoformat()] = self.used_today() + 1
        cutoff = (self.today - timedelta(days=70)).isoformat()
        self.state["requests_by_day"] = {d: n for d, n in days.items() if d >= cutoff}
        self._save()

    def read_headers(self, headers, status):
        """Trust the server when it says less is left than we counted."""
        lower = {k.lower(): v for k, v in headers.items()}

        def number(name):
            try:
                return int(float(lower.get(name, "")))
            except ValueError:
                return None

        remaining = number("x-ratelimit-requests-remaining")
        reset = number("x-ratelimit-requests-reset")
        if remaining is not None:
            self.state["remaining_reported"] = remaining
        if status == 429 or (remaining is not None and remaining <= self.stop_at):
            days = max(1, min(WINDOW_DAYS, -(-reset // 86400))) if reset and reset > 0 else 1
            self.state["exhausted_until"] = (self.today + timedelta(days=days)).isoformat()
        self._save()


def plan(config, state):
    """Today's searches: 4 FPGA in APAC, 1 software in APAC, 1 FPGA elsewhere."""
    n = state.get("runs", 0)
    apac, elsewhere = config["apac_countries"], config["elsewhere_countries"]
    picks = [("fpga", apac[(n * 4 + i) % len(apac)]) for i in range(4)]
    picks.append(("software", apac[n % len(apac)]))
    picks.append(("fpga", elsewhere[n % len(elsewhere)]))
    return picks


def _reason(response):
    """RapidAPI explains 403s in a short message, for example a missing subscription."""
    try:
        body = response.json()
        return str(body.get("message") or "")[:120] if isinstance(body, dict) else ""
    except ValueError:
        return ""


def _raw_job(item):
    options = [o for o in item.get("apply_options") or [] if o.get("apply_link")]
    direct = next((o["apply_link"] for o in options if o.get("is_direct")), None)
    is_direct = bool(item.get("job_apply_is_direct") or direct)
    link = item.get("job_apply_link") if item.get("job_apply_is_direct") or not direct else direct
    place = item.get("job_location") or ", ".join(
        p for p in (item.get("job_city"), item.get("job_state")) if p)
    description = html_to_text(item.get("job_description"))
    return {
        "ext_id": item["job_id"],
        "company": (item.get("employer_name") or UNKNOWN_EMPLOYER).strip()[:120],
        "title": (item.get("job_title") or "").strip()[:200],
        "url": link,
        "direct_link": is_direct,
        "locations": [place] if place else [],
        "country_codes": [item["job_country"]] if item.get("job_country") else [],
        "posted_at": (item.get("job_posted_at_datetime_utc") or "")[:10] or None,
        "description": description,
        "work_mode": "remote" if item.get("job_is_remote") else None,
        "salary": make(item.get("job_min_salary"), item.get("job_max_salary"), item.get("job_salary_currency"), period_of(item.get("job_salary_period"))),
        "desc_complete": len(description) >= 500 and not description.endswith(("...", "…")),
    }


def fetch(key, config, state, save, timeout, session=None, today=None):
    """Run today's searches. Returns (raw jobs, health dict)."""
    quota = Quota(state, config["daily_cap"], config["monthly_cap"], config["stop_when_remaining_at_most"], save, today)
    day = quota.today.isoformat()
    if state.get("last_run_day") == day:
        return [], {"status": "ok", "note": "already ran today", "ran": False}
    if quota.blocked_reason():
        return [], {"status": "skipped", "note": quota.blocked_reason(), "ran": False}
    searches = plan(config, state)
    state["last_run_day"] = day
    state["runs"] = state.get("runs", 0) + 1
    save()

    session = session or requests.Session()
    results = state.setdefault("last_result_by_search", {})
    jobs, errors, stopped = [], [], None
    for kind, code in searches:
        query = config["fpga_query" if kind == "fpga" else "software_query"].format(country=country_name(code))
        params = {"query": query, "country": code.lower(), "num_pages": 1, "date_posted": config["date_posted"]}
        if kind == "software":
            params["job_requirements"] = "under_3_years_experience"
        label = f"{kind} {country_name(code)}"
        try:
            quota.spend()
            response = session.get(URL, params=params, timeout=timeout, headers={
                "x-rapidapi-key": key, "x-rapidapi-host": HOST})
            quota.read_headers(response.headers, response.status_code)
            if response.status_code != 200:
                errors.append(f"{label}: HTTP {response.status_code} {_reason(response)}".strip())
                if response.status_code in (401, 403, 404, 429):
                    stopped = f"stopped after HTTP {response.status_code}"
                    break
                continue
            data = response.json().get("data") or {}
            items = data.get("jobs") if isinstance(data, dict) else data
            found = [_raw_job(i) for i in items or [] if i.get("job_id") and i.get("job_title")]
            jobs += found
            results[label] = {"day": day, "jobs": len(found)}
        except QuotaReached as exc:
            stopped = str(exc)
            break
        except (requests.RequestException, ValueError) as exc:
            errors.append(f"{label}: {type(exc).__name__}")
    save()
    empty = sorted(k for k, v in results.items() if v["jobs"] == 0)
    failed = len(errors) == len(searches) or (stopped and not jobs)
    return jobs, {
        "status": "failed" if failed else "ok",
        "note": redact("; ".join(errors + ([stopped] if stopped else []))),
        "ran": True,
        "empty_searches": empty,
    }
