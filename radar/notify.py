"""Telegram alerts. Optional."""
import requests

from .util import redact, secret


HINTS = {
    "chat not found": "TELEGRAM_CHAT_ID is not a chat this bot can write to. Open the bot in Telegram, press Start, then run `python -m radar telegram` to see the right id",
    "blocked by the user": "The bot is blocked in Telegram. Unblock it and press Start",
    "Unauthorized": "TELEGRAM_BOT_TOKEN is wrong. Copy it again from @BotFather",
}


def _why(response):
    """Telegram explains every refusal in words. Without them "HTTP 400" could mean anything."""
    try:
        reason = str(response.json().get("description") or "")[:120]
    except (ValueError, AttributeError):
        reason = ""
    hint = next((h for sign, h in HINTS.items() if sign.lower() in reason.lower()), "")
    return redact(". ".join(p for p in (f"HTTP {response.status_code}", reason, hint) if p))


def telegram_check(timeout, get=requests.get):
    """Whether alerts can arrive, without sending one. Returns lines to print."""
    token, chat = secret("TELEGRAM_BOT_TOKEN"), secret("TELEGRAM_CHAT_ID")
    if not token:
        return ["TELEGRAM_BOT_TOKEN is not set."]

    def ask(method, **params):
        return get(f"https://api.telegram.org/bot{token}/{method}", params=params, timeout=timeout)

    try:
        me = ask("getMe")
        if me.status_code != 200:
            return [_why(me)]
        lines = [f"Bot: @{me.json()['result'].get('username')}"]
        found = ask("getChat", chat_id=chat) if chat else None
        lines.append("TELEGRAM_CHAT_ID is not set." if found is None else "TELEGRAM_CHAT_ID works." if found.status_code == 200 else f"TELEGRAM_CHAT_ID does not work. {_why(found)}")
        chats = {}
        for update in ask("getUpdates").json().get("result") or []:
            where = next((update[k]["chat"] for k in ("message", "channel_post", "my_chat_member") if k in update), None)
            if where:
                chats[where["id"]] = where.get("title") or where.get("first_name") or where.get("username") or ""
        lines.append("Chats that wrote to the bot in the last day:" if chats else "Nobody wrote to the bot in the last day. Open it in Telegram, press Start and run this again.")
        return lines + [f"  {i}  {name}" for i, name in chats.items()]
    except (requests.RequestException, ValueError, KeyError) as exc:
        return [redact(f"Telegram did not answer: {type(exc).__name__}")]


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
        extra = "".join(f" · {p}" for p in (job.get("work_mode") if job.get("work_mode") != "Unspecified" else None, job.get("salary_raw")) if p)
        lines.append(f"\n{job['score']} · {job['title'][:90]}\n{job['company'][:60]} · {place} · {years}{extra}\n{job['url']}")
    if len(jobs) > len(top):
        lines.append(f"\n…and {len(jobs) - len(top)} more on the site.")
    try:
        # Sent as plain text with no parse_mode, so job titles cannot inject formatting.
        response = post(f"https://api.telegram.org/bot{token}/sendMessage", timeout=timeout, json={
            "chat_id": chat, "text": "\n".join(lines)[:4000], "link_preview_options": {"is_disabled": True}})
    except requests.RequestException as exc:
        return {"status": "failed", "note": type(exc).__name__}
    if response.status_code != 200:
        return {"status": "failed", "note": _why(response)}
    return {"status": "ok", "note": f"sent {len(top)} jobs"}

