"""Telegram alerts. Optional. The words are in message.py."""
import html
import time
from datetime import datetime, timedelta, timezone

import requests

from . import classify, marks, message
from .util import iso, redact, secret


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


def best_unapplied(jobs, marked):
    """The highest score among open jobs for me that are neither applied to nor hidden. `jobs` is sorted by score, then newest first."""
    open_ones = [j for j in jobs if j.get("for_me") and marked.get(j["id"]) not in ("applied", "hidden")]
    # max() returns the first of equals, which is the newest.
    return max(open_ones, key=lambda j: (j["score"], marked.get(j["id"]) == "saved", -1 if j.get("value_points") is None else j["value_points"]), default=None)


def pick_due(last, now, settings):
    """Whether a pick may go out without new jobs around it."""
    if not last.get("sent"):
        return True
    sent = datetime.strptime(last["sent"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    return now - sent >= timedelta(hours=settings["telegram"]["pick_every_hours"])


def compose(fresh, pick, marked, last, settings, now):
    """Every message of one run, in order. The pick is always the last one."""
    seed = f"{iso(now)[:13]}|{'|'.join(sorted(str(j.get('id')) for j in fresh))}"
    texts = message.job_messages(fresh, pick, settings, max(2, settings["telegram"]["messages_per_run"]) - bool(pick))
    if pick:
        same = last.get("pick") == pick["id"]
        texts.append(message.pick_message(pick, settings, now, seed, sum(classify.score_max(settings).values()), marked.get(pick["id"]) == "saved",
                                          any(j is pick for j in fresh), last.get("since") if same else None, same and not pick_due(last, now, settings)))
    if fresh:
        texts[0] = f"{message.opening(fresh, pick, seed)}\n\n{texts[0]}"
    return texts


def _send(texts, token, chat, timeout, pause, post, sleep, silent=False):
    """Send in order and stop at the first refusal. Only the first makes a sound, and not even that with `silent`. Returns how many arrived and why it stopped."""
    may_wait = True
    for n, text in enumerate(texts):
        if n:
            sleep(pause)  # Telegram allows about one message a second in a chat
        body = {"chat_id": chat, "text": text, "parse_mode": "HTML", "link_preview_options": {"is_disabled": True}, "disable_notification": silent or n > 0}
        try:
            response = post(f"https://api.telegram.org/bot{token}/sendMessage", timeout=timeout, json=body)
            wait = _retry_after(response) if response.status_code == 429 and may_wait else None
            if wait is not None:
                may_wait = False
                sleep(wait)
                response = post(f"https://api.telegram.org/bot{token}/sendMessage", timeout=timeout, json=body)
        except requests.RequestException as exc:
            return n, type(exc).__name__
        if response.status_code != 200:
            return n, _why(response)
    return len(texts), ""


def _retry_after(response):
    """The seconds Telegram asks for, or None when it does not say or wants more than half a minute."""
    try:
        seconds = float(response.json()["parameters"]["retry_after"])
    except (ValueError, KeyError, TypeError):
        return None
    return seconds if 0 <= seconds <= 30 else None


def send_text(text, settings, timeout=(10, 40), post=requests.post, sleep=time.sleep, silent=False):
    """Send one message. Returns why it did not arrive, or an empty text."""
    token, chat = secret("TELEGRAM_BOT_TOKEN"), secret("TELEGRAM_CHAT_ID")
    if not token or not chat:
        return "TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID is not set"
    return _send([text], token, chat, timeout, settings["telegram"]["pause_seconds"], post, sleep, silent)[1]


def _carried(job, texts):
    """Whether one of these messages holds the job."""
    url, title = html.escape(str(job.get("url") or "")), message.clean(job.get("title"), 120)
    return any(f'href="{url}"' in text or not url and title in text for text in texts)


def telegram(fresh, jobs, settings, first_run, timeout, storage, now, post=requests.post, sleep=time.sleep, read_marks=marks.read, shown=None):
    """Send the new jobs and the best job not applied to yet. Returns a health entry and never raises, so the run always goes on.

    Jobs that arrived, or that were applied to or hidden already, are added to `shown`. The others wait for the next run.
    """
    shown = [] if shown is None else shown
    token, chat = secret("TELEGRAM_BOT_TOKEN"), secret("TELEGRAM_CHAT_ID")
    if not token or not chat:
        return {"status": "skipped", "note": "TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID is not set"}
    if first_run:
        return {"status": "ok", "note": "first run, no message sent"}
    sent = 0
    try:
        last = storage.load_doc("telegram")
        if not fresh and not pick_due(last, now, settings):
            return {"status": "ok", "note": "no new matching jobs"}
        pick, marked, why = None, {}, ""
        try:
            marked = read_marks(settings)
            shown += [j for j in fresh if marked.get(j["id"]) in ("applied", "hidden")]
            fresh = [j for j in fresh if marked.get(j["id"]) not in ("applied", "hidden")]
            pick = best_unapplied(jobs, marked)
            why = "" if pick else ". No pick: no open job is left without an application"
        except Exception as exc:  # without the marks a pick could be a job already applied to
            why = f". No pick: {exc if isinstance(exc, marks.MarksError) else type(exc).__name__}"
        texts = compose(fresh, pick, marked, last, settings, now)
        if not texts:
            return {"status": "ok", "note": redact(f"no new matching jobs{why}")}
        sent, problem = _send(texts, token, chat, timeout, settings["telegram"]["pause_seconds"], post, sleep)
        arrived = [j for j in fresh if _carried(j, texts[:sent])]
        shown += arrived
        if problem:
            return {"status": "failed", "note": redact(f"sent {sent} of {len(texts)} messages. {problem}{why}")}
        if pick:
            storage.save_doc("telegram", {"pick": pick["id"], "since": last["since"] if last.get("pick") == pick["id"] and last.get("since") else iso(now), "sent": iso(now)})
        why += f". {len(fresh) - len(arrived)} more wait for the next run" if len(fresh) > len(arrived) else ""
        parts = [f"{len(arrived)} new job{'s' if len(arrived) != 1 else ''}"] * bool(arrived) + ["the top pick"] * bool(pick)
        return {"status": "ok", "note": redact(f"sent {sent} message{'s' if sent != 1 else ''} for {' and '.join(parts)}{why}")}
    except Exception as exc:
        return {"status": "failed", "note": redact(f"{type(exc).__name__} after {sent} messages")}


def preview(jobs, settings, storage, now, read_marks=marks.read):
    """The messages for the saved data as text, with the newest jobs of both tracks treated as new. Nothing is sent or saved."""
    newest = sorted((j for j in jobs if j["for_me"]), key=lambda j: j["opened_at"], reverse=True)
    chosen = {j["id"] for name, count in (("hardware", 2), ("software", 12)) for j in [j for j in newest if message.group(j) == name][:count]}
    fresh = [j for j in jobs if j["id"] in chosen]
    marked, lines = {}, [f"Preview, nothing is sent. The {len(fresh)} newest jobs for you stand in for new ones."]
    try:
        marked = read_marks(settings)
        lines.append(f"Marks read: {', '.join(f'{sum(m == kind for m in marked.values())} {kind}' for kind in ('saved', 'applied', 'hidden'))}.")
    except marks.MarksError as exc:
        lines.append(redact(f"Marks not read: {exc}. A real run would send no pick. The pick below is chosen AS IF NOTHING WERE MARKED."))
    texts = compose(fresh, best_unapplied(jobs, marked), marked, storage.load_doc("telegram"), settings, now)
    return lines + [f"\n[{n} of {len(texts)}, {message.length(text)} characters{'' if n == 1 else ', silent'}]\n{message.readable(text)}" for n, text in enumerate(texts, 1)]
