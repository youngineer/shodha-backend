"""Daily snapshots and the numbers handed to Gemini. All counting happens here or in the browser."""
from collections import Counter, defaultdict


def snapshot(jobs, day):
    """Counts per track, region and level. Percent fields use only complete descriptions ("d")."""
    cells = defaultdict(lambda: {"n": 0, "d": 0, "visa_yes": 0, "visa_no": 0, "years_n": 0, "years_sum": 0, "skills": Counter()})
    for job in jobs:
        cell = cells["|".join((job["track"], job["region"], job["level"]))]
        cell["n"] += 1
        if not job["desc_complete"]:
            continue
        cell["d"] += 1
        cell["visa_yes"] += job["visa"] == "Yes"
        cell["visa_no"] += job["visa"] == "No"
        if job["min_years"] is not None:
            cell["years_n"] += 1
            cell["years_sum"] += job["min_years"]
        cell["skills"].update(job["skills"])
    return {"day": day, "cells": {k: {**v, "skills": dict(v["skills"])} for k, v in sorted(cells.items())}}


def save_snapshot(storage, jobs, day):
    storage.save_snapshot(day, snapshot(jobs, day))


def load_history(storage, daily=60):
    """Every day for the last 60 snapshots, then one a week, to keep the page light."""
    days = storage.snapshot_days()
    return storage.load_snapshots(days[:-daily][::7] + days[-daily:])


def summary_text(jobs):
    full = [j for j in jobs if j["desc_complete"]]

    def top(items, n):
        return ", ".join(f"{k} {v}" for k, v in Counter(items).most_common(n))

    def skills(group):
        if not group:
            return "no data"
        counts = Counter(s for j in group for s in j["skills"])
        return ", ".join(f"{k} {100 * v // len(group)}%" for k, v in counts.most_common(12)) + f" (sample {len(group)})"

    lines = [f"Open jobs: {len(jobs)}. Jobs with a complete description: {len(full)}.",
             "By region: " + top((j["region"] for j in jobs), 3),
             "By level: " + top((j["level"] for j in jobs), 6),
             "Top countries: " + top((j["country"] for j in jobs if j["country"]), 10)]
    for track in ("FPGA/RTL", "Software"):
        group = [j for j in full if j["track"] == track]
        lines.append(f"{track} jobs with full descriptions: {len(group)}")
        for level in ("Entry", "Senior"):
            lines.append(f"{track} {level} skills: " + skills([j for j in group if j["level"] == level]))
        for region in ("APAC", "Other"):
            part = [j for j in group if j["region"] == region]
            yes, no = sum(j["visa"] == "Yes" for j in part), sum(j["visa"] == "No" for j in part)
            years = sorted(j["min_years"] for j in part if j["min_years"] is not None)
            median = years[len(years) // 2] if years else "unknown"
            lines.append(f"{track} {region}: {len(part)} jobs, visa support stated yes {yes}, no {no}; median minimum years {median} from {len(years)} jobs that state it")
    return "\n".join(lines)
