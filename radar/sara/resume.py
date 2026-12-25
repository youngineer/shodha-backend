"""The application sent for a job and the resume bullets that went with it. Other projects own these schemas, so this only ever selects."""
import re

import psycopg

from ..dedupe import listing_keys, norm_company, norm_title
from ..storage import StorageError

TRACK_IDS = {"fpga": "fpga_rtl", "swe": "swe_general", "hft": "hft_systems"}


def _rows(read, what, sql):
    """Rows and a note. The note names only the exception type, because the message can contain the database host."""
    if read is None:
        return [], f"No database is configured, so {what} could not be read."
    try:
        return read(sql), ""
    except (psycopg.Error, StorageError) as e:
        return [], f"Could not read {what} ({type(e).__name__})."


def _newest(rows, field):
    return sorted(rows, key=lambda r: (r[field] is not None, r[field]), reverse=True)


def applications(read):
    rows, note = _rows(read, "the applications", "select id, job_url, job_key, company, role_title, detected_track, mode_used, selected_bullet_ids, applied_at, "
                       "notes, shodha_job_id, job_description, shodha_unmarked_at from autofill.applications order by applied_at desc nulls last, id desc")
    return _newest(rows, "applied_at"), note


def _names(company):
    """The names a company goes by: those that identify it, and the parts in parentheses, which can be only a region."""
    inside = re.findall(r"\(([^)]*)\)", company or "")
    main = {norm_company(company), norm_company(re.sub(r"\([^)]*\)", " ", company or ""))}
    return main - {""}, {norm_company(part) for part in inside} - {""}


def same_company(a, b):
    (main_a, inside_a), (main_b, inside_b) = _names(a), _names(b)
    return bool(main_a & (main_b | inside_b) or inside_a & main_b)


def _closeness(a, b):
    a, b = set(norm_title(a).split()), set(norm_title(b).split())
    return len(a & b) / (len(a | b) or 1)


def match(apps, job):
    apps = _newest(apps, "applied_at")
    keys = listing_keys({"url": job.get("url") or ""})
    found = next((a for a in apps if job.get("id") and a["shodha_job_id"] == job["id"]), None)
    found = found or next((a for a in apps if keys & listing_keys({"url": a["job_url"] or ""})), None)
    if found:
        return {**found, "match": "listing"}
    same = [a for a in apps if same_company(a["company"], job.get("company"))]
    return {**max(same, key=lambda a: _closeness(a["role_title"], job.get("title"))), "match": "company"} if same else None


def _choose(verified, app, track_id):
    """The mode, the bullets and the notes for an application, or for a track when there is none."""
    notes, mode = [], "quick" if app else "fallback"
    if app and app["mode_used"] == "tailored":
        ids, by_id = app["selected_bullet_ids"] or [], {b["id"]: b for b in verified}
        chosen = [by_id[i] for i in ids if i in by_id]
        if gone := len(ids) - len(chosen):
            notes.append(f"{gone} of the {len(ids)} bullets selected for this application no longer exist or are unverified.")
        if chosen:
            return "tailored", chosen, notes
        if ids:
            mode = "fallback"
            notes.append("None of the selected bullets remain, so these are the bullets for the track.")
        else:
            notes.append("The application is marked as tailored but lists no bullets, so these are the bullets for the track.")
    ranked = sorted(verified, key=lambda b: (b["priority"] or 9, b["position"] or 0))
    tagged = [b for b in ranked if track_id in (b["tracks"] or [])]
    if not tagged:
        notes.append(f"The resume bank has no verified bullets for {track_id}, so these come from all tracks.")
    return mode, tagged or ranked, notes


def _parent(bullet, projects, experiences):
    if project := projects.get(bullet["project_id"]):
        employer = experiences.get(project["experience_id"])
        return f"{project['name']}, {employer['company']}" if employer else project["name"]
    if job := experiences.get(bullet["experience_id"]):
        return f"{job['title']}, {job['company']}"
    return "Unknown" if bullet["project_id"] or bullet["experience_id"] else "Achievement"


def _skills(skills, used, track_id):
    tagged = [s for s in skills if track_id in (s["tracks"] or [])]
    known = {s["id"] for s in skills}
    listed = [s for s in skills if not tagged or s in tagged or s["id"] in used]
    unknown = [{"name": i, "category": "", "in_bullets": True} for i in used if i not in known]
    note = f"No skill is tagged for {track_id}, so skills from all tracks are listed." if skills and not tagged else ""
    return [{"name": s["name"], "category": s["category"], "in_bullets": s["id"] in used} for s in listed] + unknown, note


def load(read, app, track):
    track_id = TRACK_IDS[track]
    bank, note = _rows(read, "the resume bullets", "select id, experience_id, project_id, text, tracks, skills, priority, verified, position from autofill.bullets")
    verified = [b for b in bank if b["verified"]]
    if not verified:
        return {"mode": "fallback", "bullets": [], "skills": [], "notes": [note or "The resume bank has no verified bullets."]}
    experiences, no_experiences = _rows(read, "the employers", "select id, company, title from autofill.experiences")
    projects, no_projects = _rows(read, "the projects", "select id, experience_id, name, stack from autofill.projects")
    skills, no_skills = _rows(read, "the skills", "select id, name, category, tracks from autofill.skills order by position, id")
    mode, chosen, notes = _choose(verified, app, track_id)
    experiences, projects = ({r["id"]: r for r in rows} for rows in (experiences, projects))
    names = {s["id"]: s["name"] for s in skills}
    bullets = [{"id": b["id"], "text": b["text"], "parent": _parent(b, projects, experiences),
                "stack": list((projects.get(b["project_id"]) or {}).get("stack") or []), "skills": [names.get(i, i) for i in b["skills"] or []]} for b in chosen]
    used = dict.fromkeys(i for b in chosen for i in b["skills"] or [])
    listed, untagged = _skills(skills, used, track_id)
    return {"mode": mode, "bullets": bullets, "skills": listed, "notes": [n for n in (*notes, no_experiences, no_projects, no_skills, untagged) if n]}


def contacts(read, company):
    rows, note = _rows(read, "the contacts", "select full_name, linkedin_url, company_name, role_title, contact_type, stage, last_contacted_at from outreach.contacts")
    kept = [r for r in rows if r["stage"] != "closed" and same_company(r["company_name"], company)]
    return [{"name": r["full_name"], "role": r["role_title"], "type": r["contact_type"], "stage": r["stage"], "url": r["linkedin_url"],
             "last_contacted": r["last_contacted_at"].strftime("%Y-%m-%d") if r["last_contacted_at"] else None} for r in _newest(kept, "last_contacted_at")], note
