"""Workday career sites. The list has no descriptions, so those are fetched separately."""
import re

from ..http import FetchError
from ..tenants import Board
from ..util import html_to_text
from .listing import Listing, too_few

PAGE = 20


def _base(company):
    host = f"https://{company.get('host') or '{tenant}.{server}.myworkdayjobs.com'.format(**company)}"
    return host, f"{host}/wday/cxs/{company['tenant']}/{company['site']}"


def site_url(company):
    """The public career site. Its robots.txt rules name this address, so they are checked against it."""
    host, _ = _base(company)
    return f"{host}/recruiting/{company['tenant']}/{company['site']}" if company.get("host") else f"{host}/{company['site']}"


def ext_id(path):
    """The requisition id at the end of the path. The rest changes when a title is edited."""
    last = path.rstrip("/").rsplit("/", 1)[-1]
    return last.rsplit("_", 1)[-1] if "_" in last else last


def _age(text):
    """Days since "Posted 3 Days Ago", or None when the words are different."""
    text = (text or "").lower()
    if "today" in text or "yesterday" in text:
        return int("yesterday" in text)
    match = re.search(r"(\d+)\+? days? ago", text)
    return int(match[1]) if match else None


class _OutOfTime(Exception):
    pass


def _page(company, http, board, term, offset):
    if board.out_of_time():
        raise _OutOfTime
    data = http.post(f"{_base(company)[1]}/jobs", json={"appliedFacets": {}, "limit": PAGE, "offset": offset, "searchText": term})
    if not isinstance(data, dict) or not isinstance(data.get("jobPostings"), list):
        raise FetchError(f"{company['tenant']}: the job list has an unexpected shape")
    return data


def _read(company, http, config, board, state):
    """Read the list from where the last run stopped, saving after every page.

    The whole board comes first, newest postings on top. A short check ends at the first page without a new posting, but only
    while the dates really run from new to old. A board that shows no more than board_cap postings is also searched by term.
    """
    def take(data):
        rows = [r for r in data["jobPostings"] if r.get("externalPath") and r.get("title")]
        for row in rows:
            state["rows"][row["externalPath"]] = [row["title"].strip(), row.get("locationsText") or "", row.get("remoteType")]
        state["paths"] = list(dict.fromkeys([*state["paths"], *(r["externalPath"] for r in rows)]))
        state["pages"] += 1
        return rows

    def new_ones_end_here(rows):
        for row in rows:
            age = _age(row.get("postedOn"))
            if age is None or age < state["age"]:
                state["full"] = True  # the order cannot be trusted, so read everything
                return False
            state["age"] = age
        return all(ext_id(r["externalPath"]) in board.ids for r in rows)

    while state["search"] == 0 or state["capped"] and state["search"] <= len(config["searches"]):
        term = config["searches"][state["search"] - 1] if state["search"] else ""
        resumed = state["offset"]
        if resumed:
            state["age"] = 0
        data = _page(company, http, board, term, 0)  # only the first page tells the total, and new postings appear there
        total = data.get("total") or 0
        if not state["search"] and total >= config.get("board_cap", 2000):
            state["capped"] = True
        rows = take(data)
        ended = not state["full"] and new_ones_end_here(rows)
        # Postings move up when others close, so the page before the last one is read again.
        offset = max(PAGE, resumed - PAGE)
        while offset < total and not ended:
            state["offset"] = offset
            board.save()
            rows = take(_page(company, http, board, term, offset))
            if not rows:
                break
            ended = not state["full"] and new_ones_end_here(rows)
            offset += PAGE
        if not state["full"]:
            return total
        state["short"] += max(0, total - len(state["paths"]))
        state["total"] = state.get("total") or total
        state.update(search=state["search"] + 1, offset=0, paths=[])
        board.save()


def _raw(company, path, row):
    title, place, mode = row
    return {"ext_id": ext_id(path), "title": title, "url": f"{site_url(company)}{path}", "path": path, "locations": [place], "country_codes": [],
            "posted_at": None, "description": None, "work_mode": mode}


def fetch(company, http, config, board=None):
    """`board` remembers the reading between runs. Without one, everything is read now."""
    board = board or Board()
    http.require_allowed(f"{site_url(company)}/")
    state = board.begin()
    state["pages"] = 0
    problem = ""
    try:
        _read(company, http, config, board, state)
    except _OutOfTime:
        problem = "time for this run used"
    except FetchError as exc:
        if not state["pages"]:
            raise
        problem = str(exc)
    board.save()
    rows = {**board.waiting, **state["rows"]}
    jobs = {}
    for path, row in rows.items():
        jobs.setdefault(ext_id(path), _raw(company, path, row))
    if problem:
        return Listing(list(jobs.values()), False, state.get("total"), True, f"{problem}. {len(state['rows'])} postings read so far, the next run continues there", partial=True)

    full, total, capped = state["full"], state.get("total"), state["capped"]
    short = full and too_few(total - state["short"], total)

    def done(waiting=()):
        """The new postings count as known only now that they are saved."""
        board.finish([ext_id(p) for p in state["rows"]], full and not short, {p: r for p, r in rows.items() if ext_id(p) in set(waiting)})

    note = f"the site says {total} jobs but its pages held {total - state['short']}" if short else (
        f"the site shows at most {total} jobs, so searches fill in the rest" if capped and full else "" if full else "new postings only")
    return Listing(list(jobs.values()), bool(full and not capped and not state["short"]), None if capped or not full else total, not full, note, partial=short, done=done)


def describe(company, http, path):
    """Full details for one posting. Raises FetchError when it is gone."""
    _, base = _base(company)
    info = http.get(f"{base}{path}")["jobPostingInfo"]
    country = ((info.get("jobRequisitionLocation") or {}).get("country") or info.get("country") or {}).get("descriptor")
    first = info.get("location") or ""
    if country and country.lower() not in first.lower():
        first = f"{first}, {country}"
    return {
        "title": (info.get("title") or "").strip(),
        "locations": [first] + [loc for loc in info.get("additionalLocations") or []],
        "posted_at": info.get("startDate"),
        "description": html_to_text(info.get("jobDescription")),
        "work_mode": info.get("remoteType"),
        "open": info.get("posted") is not False,
    }
