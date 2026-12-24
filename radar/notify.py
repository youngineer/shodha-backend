"""Telegram alerts and the weekly Gemini summary. Both optional."""
import re
from datetime import date

import requests

from .util import iso, redact, secret


def telegram(jobs, settings, first_run, timeout, post=requests.post):
    token, chat = secret("TELEGRAM_BOT_TOKEN"), secret("TELEGRAM_CHAT_ID")
    if not token or not chat:
        return {"status": "skipped", "note": "TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID is not set"}
    if first_run:
        return {"status": "ok", "note": "first run, no message sent"}
    if not jobs:
        return {"status": "ok", "note": "no new matching jobs"}
    top = sorted(jobs, key=lambda j: -j["score"])[: settings["telegram"]["max_jobs_per_run"]]
    lines = [f"Job Radar: {len(jobs)} new matching job{'s' if len(jobs) != 1 else ''}"]
    for job in top:
        years = "years not stated" if job["min_years"] is None else f"{job['min_years']}+ years"
        place = ", ".join(p for p in (job["city"], job["country"]) if p) or "Location not stated"
        lines.append(f"\n{job['score']} · {job['title'][:90]}\n{job['company'][:60]} · {place} · {years}\n{job['url']}")
    if len(jobs) > len(top):
        lines.append(f"\n…and {len(jobs) - len(top)} more on the site.")
    try:
        # Sent as plain text with no parse_mode, so job titles cannot inject formatting.
        response = post(f"https://api.telegram.org/bot{token}/sendMessage", timeout=timeout, json={
            "chat_id": chat, "text": "\n".join(lines)[:4000], "link_preview_options": {"is_disabled": True}})
    except requests.RequestException as exc:
        return {"status": "failed", "note": type(exc).__name__}
    if response.status_code != 200:
        return {"status": "failed", "note": f"HTTP {response.status_code}"}
    return {"status": "ok", "note": f"sent {len(top)} jobs"}


PROMPT = """You are summarising job-market statistics for an entry-level engineer in India who wants an FPGA/RTL or software job abroad, ideally in APAC.
All numbers below were computed by code. Use only these numbers. Do not calculate new figures, do not guess causes, and say so when a sample is small.
Write 120 to 180 words of plain text: no markdown, no headings. Cover what is in demand, how entry level differs from senior, visa support, and two concrete skills to learn next.

{stats}"""


def gemini(stats_text, saved, settings, now, timeout, post=requests.post):
    """At most one request a week, counting failed ones. Returns (insights to save, health)."""
    key, model = secret("GEMINI_API_KEY"), secret("GEMINI_MODEL")
    if not key or not model:
        return saved, {"status": "skipped", "note": "GEMINI_API_KEY or GEMINI_MODEL is not set"}
    if not re.fullmatch(r"(?:models/)?[\w.-]+", model):
        return saved, {"status": "failed", "note": "GEMINI_MODEL is not a valid model name"}
    last = saved.get("last_attempt")
    if last and (now.date() - date.fromisoformat(last[:10])).days < settings["gemini"]["days_between_calls"]:
        return saved, {"status": saved.get("last_status", "ok"), "note": f"last call {last[:10]}, runs weekly"}
    saved = {**saved, "last_attempt": iso(now)}
    try:
        response = post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model.removeprefix('models/')}:generateContent",
            timeout=timeout, headers={"x-goog-api-key": key},
            json={"contents": [{"role": "user", "parts": [{"text": PROMPT.format(stats=stats_text)}]}]})
        if response.status_code != 200:
            saved["last_status"] = "failed"
            return saved, {"status": "failed", "note": f"HTTP {response.status_code}, next try in a week"}
        parts = response.json()["candidates"][0]["content"]["parts"]
        text = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
    except (requests.RequestException, ValueError, KeyError, IndexError, TypeError) as exc:
        saved["last_status"] = "failed"
        return saved, {"status": "failed", "note": redact(type(exc).__name__) + ", next try in a week"}
    saved.update(text=text[:3000], generated_at=iso(now), last_status="ok")
    return saved, {"status": "ok", "note": "summary updated"}
