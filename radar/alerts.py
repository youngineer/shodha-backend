"""What has been sent already, and which sources have gone quiet.

A job is new until a message with it has arrived in Telegram. So nothing is lost when a run stops halfway, when Telegram is
down, or when a source comes back after days with more jobs than one run may send.
"""
from collections import defaultdict
from datetime import timedelta

from . import message, notify
from .util import iso

FORGET_DAYS = 200  # longer than any posting stays in "Fits me"


def _ids(job):
    return {job["id"], *(job.get("also") or [])}


class Outbox:
    """The document "alerts": {"seen": {job id: the last day it was listed}}."""

    def __init__(self, storage, jobs, now):
        self.storage, self.jobs, self.today, self.now = storage, jobs, now.date().isoformat(), now
        doc = storage.load_doc("alerts")
        self.seen = doc.get("seen", {})
        if not doc:  # the first run with an outbox: earlier runs have dealt with everything they found
            self.mark([j for j in jobs if j["first_seen"] < iso(now)])

    def mark(self, jobs):
        for job in jobs:
            self.seen.update(dict.fromkeys(_ids(job), self.today))

    def pending(self):
        """Jobs for me that no message has carried, whichever run or source found them first."""
        return [j for j in self.jobs if j["for_me"] and not _ids(j) & self.seen.keys()]

    def save(self):
        self.mark([j for j in self.jobs if _ids(j) & self.seen.keys()])
        oldest = (self.now - timedelta(days=FORGET_DAYS)).date().isoformat()
        self.storage.save_doc("alerts", {"seen": {k: day for k, day in self.seen.items() if day >= oldest}})


def flag_stale(sources, settings, now):
    """Set `stale` on every source without a successful check within the limit. Returns those sources by id."""
    limit = iso(now - timedelta(hours=settings["staleness"]["warn_after_hours"]))
    for entry in sources.values():
        entry["stale"] = (entry.get("last_success") or entry.get("tracked_since") or "") < limit
    return {k: v for k, v in sources.items() if v["stale"]}


def _when(entry):
    return f"last checked {message._day(entry['last_success'])}" if entry.get("last_success") else "never checked"


def stale_message(stale, hours):
    """One message for every quiet source, however many there are."""
    groups = defaultdict(list)
    for entry in sorted(stale.values(), key=lambda x: (x.get("last_success") or "", x["name"])):
        groups[entry.get("source") or "board"].append(f"{message.clean(entry['name'], 40)} ({_when(entry)})")
    lines = [f"<b>{len(stale)} source{'s' if len(stale) != 1 else ''} without a complete check for {hours} hours</b>",
             "Jobs there may be missing from your list. Their last known jobs are kept, and every run tries again."]
    for source, names in sorted(groups.items(), key=lambda item: -len(item[1])):
        room, shown = (message.LIMIT - 600) // len(groups), []
        for name in names:
            if sum(map(len, shown)) + 2 * len(shown) + len(name) > room:
                break
            shown.append(name)
        left = len(names) - len(shown)
        lines.append(f"<b>{message.clean(source, 30).capitalize()}</b>: {', '.join(shown)}" + (f" and {left} more" if left else ""))
    return "\n\n".join(lines)


def warn_stale(storage, stale, settings, now, send=notify.send_text):
    """Warn when a source goes quiet, and remind once in a while. Returns a note for the health page."""
    rules = settings["staleness"]
    warned = {k: at for k, at in storage.load_doc("stale_alerts").get("warned", {}).items() if k in stale}  # a source that recovered can be warned about again
    again = iso(now - timedelta(days=rules["remind_every_days"]))
    note = f"{len(stale)} sources without a recent check" if stale else ""
    if any(warned.get(k, "") < again for k in stale):
        problem = send(stale_message(stale, rules["warn_after_hours"]), settings)
        if problem:
            return f"{note}, but the warning was not sent: {problem}"
        warned = dict.fromkeys(stale, iso(now))
    storage.save_doc("stale_alerts", {"warned": warned})
    return note
