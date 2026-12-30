"""What we remember about Workday employers between runs: who asked us to stop, until when, and how far each list was read.

Every employer has a host of its own (kla.wd1.myworkdayjobs.com), and a refusal by one says nothing about the others.
"""
from datetime import timedelta

from .util import iso, now_utc

ROBOTS_HOURS = 24  # RFC 9309 allows keeping robots.txt for a day
PROGRESS_DAYS = 7


def _age_limit(now, **span):
    return iso(now - timedelta(**span))


class Tenants:
    """Cooldowns per host, in the document "workday". Saved on every change, so a stopped run loses nothing."""

    def __init__(self, storage, config, clock=now_utc, log=lambda message: None):
        self.storage, self.config, self.clock, self.log = storage, config, clock, log
        self.hosts = storage.load_doc("workday").get("hosts", {})

    def save(self):
        self.storage.save_doc("workday", {"hosts": self.hosts})

    def next_try(self, host):
        """When this host may be asked again, or None when it may be asked now."""
        until = self.hosts.get(host, {}).get("next_try")
        return until if until and until > iso(self.clock()) else None

    def challenged(self, error):
        """Wait twice as long after each refusal in a row, and never less than the site asked for."""
        entry = self.hosts.setdefault(error.host, {})
        entry["challenges"] = entry.get("challenges", 0) + 1
        hours = min(self.config["cooldown_hours"] * 2 ** (entry["challenges"] - 1), self.config["cooldown_max_hours"])
        now = self.clock()
        entry["next_try"] = iso(now + max(timedelta(hours=hours), timedelta(seconds=error.retry_after or 0)))
        entry.update(last_challenge=iso(now), evidence=error.evidence)
        self.save()
        self.log(f"  {error.host}: challenge {entry['challenges']} in a row, next try after {entry['next_try']}. {error.evidence}")

    def answered(self, host):
        entry = self.hosts.setdefault(host, {})
        if entry.get("challenges"):
            entry.update(challenges=0, next_try=None)
            self.save()

    def robots(self):
        fresh = _age_limit(self.clock(), hours=ROBOTS_HOURS)
        return {host: e["robots"] for host, e in self.hosts.items() if e.get("robots") is not None and e.get("robots_at", "") > fresh}

    def keep_robots(self, texts):
        kept = self.robots()
        for host, text in texts.items():
            if host not in kept:
                self.hosts.setdefault(host, {}).update(robots=text, robots_at=iso(self.clock()))
        self.save()


class Board:
    """How far one employer's list has been read, in a document of its own. Saved after every page.

    ids: every posting seen so far, so a short check knows where the new ones end.
    progress: an unfinished reading, continued by the next run.
    waiting: postings whose description is still to be read. A short check does not list them again.
    """

    def __init__(self, storage=None, cid="", full_hours=0, capped_hours=0, clock=now_utc, out_of_time=lambda: False):
        self._storage, self._name, self._clock, self.out_of_time = storage, f"workday_board_{cid}", clock, out_of_time
        doc = storage.load_doc(self._name) if storage else {}
        self.ids, self.full_at, self.progress = set(doc.get("ids", [])), doc.get("full_at"), doc.get("progress")
        self.waiting = doc.get("waiting", {})
        if self.progress and self.progress["started"] < _age_limit(clock(), days=PROGRESS_DAYS):
            self.progress = None
        self.capped = doc.get("capped", False)  # the site shows only part of this board, so a full reading takes hours
        self.full_due = not self.full_at or self.full_at < _age_limit(clock(), hours=capped_hours if self.capped else full_hours)

    def begin(self):
        if not self.progress:
            self.progress = {"started": iso(self._clock()), "full": self.full_due, "search": 0, "offset": 0, "age": 0, "rows": {}, "paths": [], "short": 0, "capped": False}
        return self.progress

    def save(self):
        if self._storage:
            self._storage.save_doc(self._name, {"ids": sorted(self.ids), "full_at": self.full_at, "progress": self.progress, "waiting": self.waiting, "capped": self.capped})

    def finish(self, ids, full, waiting):
        self.waiting = waiting
        if full:
            self.ids, self.full_at, self.capped = set(ids), self.progress["started"], self.progress["capped"]
        else:
            self.ids |= set(ids)
        self.progress = None
        self.save()
