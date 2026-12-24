"""Workday career sites. The list has no descriptions, so those are fetched separately."""
from ..util import html_to_text

PAGE = 20


def _base(company):
    host = f"https://{company['tenant']}.{company['server']}.myworkdayjobs.com"
    return host, f"{host}/wday/cxs/{company['tenant']}/{company['site']}"


def ext_id(path):
    """The requisition id at the end of the path. The rest changes when a title is edited."""
    last = path.rstrip("/").rsplit("/", 1)[-1]
    return last.rsplit("_", 1)[-1] if "_" in last else last


def fetch(company, http, config):
    host, base = _base(company)
    found, complete = {}, True
    for term in config["searches"]:
        total = None
        for page in range(config["max_pages_per_search"]):
            body = {"appliedFacets": {}, "limit": PAGE, "offset": page * PAGE, "searchText": term}
            data = http.post(f"{base}/jobs", json=body)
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
                    "url": f"{host}/{company['site']}{path}",
                    "path": path,
                    "locations": [item.get("locationsText") or ""],
                    "country_codes": [],
                    "posted_at": None,
                    "description": None,
                })
            if len(postings) < PAGE or (page + 1) * PAGE >= total:
                break
        else:
            complete = False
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
        "open": info.get("posted") is not False,
    }
