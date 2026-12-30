"""Oracle Taleo Enterprise career sections (<tenant>.taleo.net), through the JSON search their own job page calls. Not documented.

robots.txt, 30 December 2026 (textron, hdr and valero.taleo.net): none (404).
Which columns a list has is up to the employer, so dates and places are recognised by what they look like.
"""
import json
import re
from datetime import datetime
from urllib.parse import unquote

from ..geo import find_places
from ..http import FetchError
from ..util import html_to_text
from .listing import Listing

_PORTAL = re.compile(r"portalNo:\s*'(\d+)'")
_FILL = re.compile(r"fillList\('requisitionDescriptionInterface',\s*'descRequisition',\s*\[(.*?)\]\);", re.S)
_VALUE = re.compile(r"'((?:[^'\\]|\\.)*)'", re.S)
_MANY = re.compile(r"multiple locations", re.I)


def company_key(company):
    return f"{company['tenant']}-{company['section']}".lower()


def home(company):
    return f"https://{company['tenant']}.taleo.net/"


def _base(company):
    return f"{home(company)}careersection"


def _query(page):
    empty = {"searchFilterSelections": []}
    return {"multilineEnabled": False, "sortingSelection": {"sortBySelectionParam": "3", "ascendingSortingOrder": "false"},
            "fieldData": {"fields": {"KEYWORD": "", "LOCATION": ""}, "valid": True}, "filterSelectionParam": empty,
            "advancedSearchFiltersSelectionParam": empty, "pageNo": page}


def _date(text):
    text = re.sub(r",? \d+:\d\d:\d\d.*$", "", str(text)).strip()
    for form in ("%m/%d/%Y", "%b %d, %Y", "%d-%b-%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, form).strftime("%Y-%m-%d")
        except ValueError:
            pass
    return None


def _job(company, item):
    column = item["column"]
    places = []
    for i in item.get("locationsColumns") or []:
        try:
            places += json.loads(column[i] or "[]")
        except ValueError:
            places.append(column[i])
    number = str(item["contestNo"])
    path = f"/careersection/{company['section']}/jobdetail.ftl?job={number}&lang=en"
    return {
        "ext_id": number, "title": str(column[item.get("linkedColumn") or 0]).strip(), "url": home(company).rstrip("/") + path, "path": path,
        "locations": [p for p in places if p and not _MANY.search(p)], "country_codes": [],
        "posted_at": next((d for d in map(_date, column) if d), None), "description": None,
    }


def fetch(company, http, config=None):
    portal = company.get("portal")
    if not portal:
        match = _PORTAL.search(http.get_text(f"{_base(company)}/{company['section']}/jobsearch.ftl?lang=en"))
        if not match:
            raise FetchError(f"{company['tenant']}.taleo.net: no job search in section {company['section']}")
        portal = match[1]
    jobs, total = {}, None
    for page in range(1, (config or {}).get("max_pages", 100) + 1):
        # Without a tz header the server answers 500.
        data = http.post(f"{_base(company)}/rest/jobboard/searchjobs?lang=en&portal={portal}", json=_query(page), headers={"tz": "GMT+00:00"})
        try:
            if data["careerSectionUnAvailable"]:
                raise FetchError(f"{company['tenant']}.taleo.net: the career section is unavailable")
            total = int(data["pagingData"]["totalCount"])
            found = [_job(company, item) for item in data["requisitionList"]]
        except (KeyError, TypeError, ValueError, IndexError):
            raise FetchError(f"{company['tenant']}.taleo.net: unexpected answer from the job search") from None
        new = {j["ext_id"]: j for j in found if j["ext_id"] not in jobs}
        jobs.update(new)
        if len(jobs) >= total or not new:
            break
    return Listing(list(jobs.values()), len(jobs) >= total, total)


def parse_job(html):
    match = _FILL.search(html)
    values = [unquote(re.sub(r"\\(.)", r"\1", v)) for v in _VALUE.findall(match[1])] if match else []
    if len(values) < 12 or not values[9].strip():
        raise FetchError("this Taleo job page holds no job", 404)
    # The rest of the list repeats most values and sits in an order each employer chooses.
    rest = list(dict.fromkeys(v.strip() for v in values[11:] if v.strip()))
    text = [html_to_text(v.removeprefix("!*!")) for v in rest if v.startswith("!*!") or len(v) >= 200]
    if not text:
        raise FetchError("this Taleo job page has no description")
    places = [p.strip() for v in rest if len(v) < 1000 and not v.startswith("!*!") and re.match(r"[A-Z][\w .]+-[A-Z]", v) for p in v.split(", ") if find_places([p.replace("-", ", ")])]
    return {"title": html_to_text(values[9]), "locations": places, "posted_at": next((d for d in map(_date, rest) if d), None),
            "description": "\n".join(text), "work_mode": None, "open": True}


def describe(company, http, path):
    return parse_job(http.get_text(home(company).rstrip("/") + path))
