"""Job records, and the rules for opening and closing them."""
from .util import iso


class CompanyStore:
    """The saved jobs of one company."""

    def __init__(self, storage, company_id):
        self.storage, self.company_id = storage, company_id
        saved = storage.load_company(company_id)
        self.jobs = saved.get("jobs", {})
        # Generic titles whose description turned out to be irrelevant. Remembered to avoid fetching them again.
        self.skipped = set(saved.get("skipped", []))
        self.skipped_version = saved.get("skipped_version")
        self.never_read = not self.jobs and self.skipped_version is None
        # The first reading of a new source: when it was, postings whose text was still missing, and whether the list was cut off.
        self.first_load = saved.get("first_load") or {}

    def save(self, version):
        self.storage.save_company(self.company_id, {"jobs": self.jobs, "skipped": sorted(self.skipped), "skipped_version": version,
                                                    **({"first_load": self.first_load} if self.first_load else {})})


def mark_seen(record, now):
    # last_seen is a date, so an unchanged job changes its file once a day and not on every run.
    record["last_seen"] = now.date().isoformat()
    record["missing_days"] = []
    record["closed_at"] = None


def mark_missing(record, now, days_needed):
    """Count one day of successful fetches without the job. Close it on the last one."""
    if record.get("closed_at"):
        return False
    today = now.date().isoformat()
    days = record.setdefault("missing_days", [])
    if today not in days:
        days.append(today)
    if len(days) >= days_needed:
        record["closed_at"] = iso(now)
        return True
    return False
