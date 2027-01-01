"""Market numbers for six rolling windows, and the overview written from them.

All counting is done here. The model only gets finished figures. The page repeats the same counting in the browser
(site/trends.js) because there it has to follow the filters.
"""
from collections import Counter
from datetime import datetime, timedelta, timezone
from statistics import mean, median

from .llm import LlmError
from .util import iso

WINDOWS = {"daily": 1, "weekly": 7, "biweekly": 14, "monthly": 30, "quarterly": 90, "yearly": 365}
CLOSED_FIELDS = ("track", "region", "level", "work_mode", "company_type", "skills", "visa", "relocation", "desc_complete",
                 "salary_usd_annual_est", "posted_at", "first_seen", "closed_at", "company", "country", "living_usd", "value_points", "value_tier")


def opened_at(job):
    """When a job opened: the employer's date when it is earlier than the day we first saw it."""
    seen = job["first_seen"]
    posted = (job.get("posted_at") or "")[:10]
    return min(seen, f"{posted}T23:59:59Z") if len(posted) == 10 else seen


def _parse(text):
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def _pay(jobs):
    values = [j["salary_usd_annual_est"] for j in jobs if j.get("salary_usd_annual_est")]
    return {"n": len(values), "median_usd": round(median(values)), "average_usd": round(mean(values))} if values else {"n": 0}


def _share(jobs, name, default):
    return dict(Counter(j.get(name) or default for j in jobs).most_common())


def window_stats(jobs, days, now, started):
    """Figures for the jobs that opened in the last `days`. Changes appear only when both periods were collected in full."""
    start, before = iso(now - timedelta(days=days)), iso(now - timedelta(days=2 * days))
    new = [j for j in jobs if opened_at(j) >= start]
    earlier = [j for j in jobs if before <= opened_at(j) < start]
    comparable = started <= before
    full = [j for j in new if j.get("desc_complete")]
    old_full = [j for j in earlier if j.get("desc_complete")]
    counts, old_counts = (Counter(s for j in group for s in j.get("skills") or []) for group in (full, old_full))

    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0].lower()))  # ties by name, as on the page

    def percent(n, group):
        return int(100 * n / len(group) + 0.5) if group else 0  # halves go up, as in the browser

    skills = [{"skill": s, "jobs": n, "share": percent(n, full), **({"change": percent(n, full) - percent(old_counts[s], old_full)} if comparable and old_full else {})}
              for s, n in ranked[:15]]
    junior, senior = [j for j in full if j["level"] in ("Entry", "Mid")], [j for j in full if j["level"] == "Senior"]
    gap = []
    if len(junior) >= 5 and len(senior) >= 5:
        for s, _ in ranked[:12]:
            gap.append({"skill": s, "entry_mid": percent(sum(s in j["skills"] for j in junior), junior), "senior": percent(sum(s in j["skills"] for j in senior), senior)})
    return {
        "days": days,
        "open_now": sum(not j.get("closed_at") for j in jobs),
        "added": len(new),
        "closed": sum((j.get("closed_at") or "") >= start for j in jobs),
        **({"added_before": len(earlier)} if comparable else {}),
        "with_full_text": len(full),
        "skills": skills,
        "entry_mid_vs_senior": {"entry_mid_jobs": len(junior), "senior_jobs": len(senior), "skills": gap},
        "work_mode": _share(new, "work_mode", "Unspecified"),
        "relocation": _share(full, "relocation", "Not stated"),
        "visa": _share(full, "visa", "Not stated"),
        "company_type": _share(new, "company_type", "Not known"),
        "region": _share(new, "region", "Other"),
        "salary": {"all": _pay(new), **{name: {k: v for k in keys if (v := _pay([j for j in new if j[name] == k]))["n"]} for name, keys in (
            ("track", ("FPGA/RTL", "Software", "ASIC/Verification", "Embedded/Firmware")), ("level", ("Entry", "Mid", "Senior")), ("region", ("APAC", "Other", "India")))}},
    }


def compute(jobs, now, started):
    """{"collected_days", "windows"} from open and recently closed jobs."""
    collected = max(0, (now - _parse(started)).days)
    return {"collected_days": collected, "windows": {name: window_stats(jobs, days, now, started) for name, days in WINDOWS.items()}}


SCHEMA = {"type": "object", "properties": {name: {"type": "string"} for name in WINDOWS}, "required": list(WINDOWS)}

PROMPT = """You are summarising job-market statistics for an entry-level engineer from India who wants an FPGA/RTL or software job abroad, ideally in Asia-Pacific.
All numbers were computed by code. Use only these numbers. Do not calculate new figures and do not guess causes.

Write one overview for each time window: daily, weekly, biweekly, monthly, quarterly, yearly.
- 50 to 90 words each, plain text, no markdown, no headings.
- Say what stands out in that window: demand, skills, entry and mid level against senior, work mode, pay, relocation and visa help, startups against established employers.
- Do not repeat the same sentences in every window. Say how a longer window differs from a shorter one.
- "added" counts jobs that opened inside the window. "change" is in percentage points against the period before. When it is absent there is no comparison yet, so do not claim growth or decline.
- Collected so far: {collected}. For windows longer than that, say so, because jobs that closed earlier are missing.
- Say when a sample is small. Pay figures are rough US dollar equivalents per year.

{stats}"""


def _lines(stats):
    """The figures in few words, to keep the request small."""
    out = []
    for name, w in stats["windows"].items():
        pay = w["salary"]
        money = lambda p: f"median ${p['median_usd']:,}, average ${p['average_usd']:,} (n={p['n']})"  # noqa: E731
        out.append(f"## {name}: last {w['days']} days")
        out.append(f"added {w['added']}" + (f" (period before {w['added_before']})" if "added_before" in w else "") + f", closed {w['closed']}, open now {w['open_now']}, full text for {w['with_full_text']}")
        out.append("skills: " + ", ".join(f"{s['skill']} {s['share']}%" + (f" (change {s['change']:+})" if "change" in s else "") for s in w["skills"]))
        gap = w["entry_mid_vs_senior"]
        out.append(f"entry+mid ({gap['entry_mid_jobs']} jobs) vs senior ({gap['senior_jobs']} jobs): " + ", ".join(f"{g['skill']} {g['entry_mid']}% vs {g['senior']}%" for g in gap["skills"]))
        for field in ("work_mode", "relocation", "visa", "company_type", "region"):
            out.append(f"{field}: " + ", ".join(f"{k} {v}" for k, v in w[field].items()))
        if pay["all"]["n"]:
            out.append("pay: all " + money(pay["all"]) + "".join(f"; {k} {money(v)}" for part in ("track", "level", "region") for k, v in pay[part].items()))
    return "\n".join(out)


def write_overview(gemini, stats, saved, now, fresh, force=False, log=print):
    """One request for all six windows. Returns (document to save, health entry).

    The overview model gets a single try. If that fails, the small model steps in, and if that fails too the last overview
    stays, with its date. The entry has "out_of_quota" when used up allowances are the only reason.
    """
    if not gemini.key:
        return saved, {"status": "skipped", "note": "GEMINI_API_KEY is not set"}
    if not fresh and not force and saved.get("overviews"):
        return saved, {"status": "ok", "note": "no new jobs in this run, the last overview stays"}
    if not stats["windows"]["yearly"]["added"]:
        return saved, {"status": "ok", "note": "no jobs to describe yet"}
    prompt = PROMPT.format(collected=f"{stats['collected_days']} days of data" if stats["collected_days"] else "less than one day of data", stats=_lines(stats))
    problems, limited = [], []
    for role in ("overview", "jobs"):
        try:
            answer = gemini.ask(role, prompt, SCHEMA)
            texts = {name: str(answer[name]).strip()[:1500] for name in WINDOWS if str(answer.get(name) or "").strip()}
            if len(texts) < len(WINDOWS):
                raise LlmError(f"{gemini.name(role)}: a window is missing from the answer")
        except (LlmError, AttributeError, TypeError) as exc:
            problems.append(str(exc) if isinstance(exc, LlmError) else f"{gemini.name(role)}: unexpected answer")
            limited.append(getattr(exc, "limited", False))
            log(f"  Gemini: {problems[-1]}")
            continue
        note = f"written by {gemini.name(role)}" + (f" because {problems[0]}" if problems else "")
        return {"overviews": texts, "model": gemini.name(role), "generated_at": iso(now), "collected_days": stats["collected_days"]}, {"status": "ok", "note": note}
    kept = f", the overview of {saved['generated_at'][:10]} stays" if saved.get("overviews") else ""
    return saved, {"status": "failed", "note": "; ".join(problems)[:200] + kept, **({"out_of_quota": True} if all(limited) else {})}


def headline(taken_at, stats):
    """The few figures of one run that the page draws over time."""
    day = stats["windows"]["daily"]
    month = stats["windows"]["monthly"]
    return {"at": taken_at, "open": day["open_now"], "added_24h": day["added"], "remote": month["work_mode"].get("Remote", 0), "added_30d": month["added"], "median_usd": month["salary"]["all"].get("median_usd")}
