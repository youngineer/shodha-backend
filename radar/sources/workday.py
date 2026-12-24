"""Workday career sites. The list has no descriptions, so those are fetched separately."""
from ..util import html_to_text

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


def _search(company, http, term, most, found, give_up=False):
    """Read up to `most` results into found. Returns whether that was all of them.

    With give_up, stop after the first page when there are more than that.
    """
    _, base = _base(company)
    total = None
    for page in range(-(-most // PAGE)):
        data = http.post(f"{base}/jobs", json={"appliedFacets": {}, "limit": PAGE, "offset": page * PAGE, "searchText": term})
        if total is None:
            total = data.get("total") or 0  # later pages report 0
        postings = data.get("jobPostings") or []
        for item in postings:
            path = item.get("externalPath")
            if not path or not item.get("title"):
                continue
            found.setdefault(ext_id(path), {
                "ext_id": ext_id(path),
                "title": item["title"].strip(),
                "url": f"{site_url(company)}{path}",
                "path": path,
                "locations": [item.get("locationsText") or ""],
                "country_codes": [],
                "posted_at": None,
                "description": None,
                "work_mode": item.get("remoteType"),
            })
        if len(postings) < PAGE or (page + 1) * PAGE >= total:
            return True
        if give_up and total > most:
            break
    return False


def fetch(company, http, config):
    http.require_allowed(f"{site_url(company)}/")
    found, complete = {}, True
    small = config.get("list_whole_board_up_to", 0)
    if small:
        # A small board takes fewer requests to read in full than to search.
        if _search(company, http, "", small, found, give_up=True):
            return list(found.values()), True
    for term in config["searches"]:
        complete = _search(company, http, term, config["max_pages_per_search"] * PAGE, found) and complete
    return list(found.values()), complete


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
