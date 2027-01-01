"""How long each part of a run takes, and how much of that is waiting for the database."""
import os
import time
from contextlib import contextmanager

_rows = []
NOTICE_LENGTH = 200  # the log cuts a line at 300 characters, and the title is part of it


def add(name, seconds, db_seconds=0.0, db_requests=0, note=""):
    _rows.append({"name": name, "seconds": seconds, "db_seconds": db_seconds, "db_requests": db_requests, "note": note})


@contextmanager
def phase(name, storage=None):
    """Time the block, also when it fails. Yields a list for notes, such as how many requests were sent."""
    notes, start = [], time.monotonic()
    waited, asked = getattr(storage, "db_seconds", 0.0), getattr(storage, "db_requests", 0)
    try:
        yield notes
    finally:
        add(name, time.monotonic() - start, getattr(storage, "db_seconds", 0.0) - waited, getattr(storage, "db_requests", 0) - asked, ", ".join(notes))


def report(title, log):
    """Write the phases to the log, the page of the run and an annotation, then start again.

    All three are public, so names and notes are fixed words and counts. The annotation can be read without signing in to GitHub.
    """
    rows, _rows[:] = list(_rows), []
    if not rows:
        return
    lines = [f"{r['name']} {r['seconds']:.1f}s" + (f" (database {r['db_seconds']:.1f}s in {r['db_requests']})" if r["db_requests"] else "") + (f" [{r['note']}]" if r["note"] else "")
             for r in rows]
    for line in lines:
        log(f"  time: {line}")
    if os.environ.get("GITHUB_ACTIONS"):
        parts = [""]
        for line in lines:
            if parts[-1] and len(parts[-1]) + len(line) + 2 > NOTICE_LENGTH:
                parts.append("")
            parts[-1] += f"; {line}" if parts[-1] else line
        for n, text in enumerate(parts, 1):
            log(f"::notice title=Time of {title} ({n} of {len(parts)})::{text}")
    if path := os.environ.get("GITHUB_STEP_SUMMARY"):
        table = [f"### Time of {title}", "", "| Phase | Seconds | Database seconds | Database requests | Note |", "|---|---:|---:|---:|---|"]
        table += [f"| {r['name']} | {r['seconds']:.1f} | {r['db_seconds']:.1f} | {r['db_requests']} | {r['note']} |" for r in rows]
        with open(path, "a", encoding="utf-8") as f:
            f.write("\n".join(table) + "\n\n")
