"""Oracle Recruiting Cloud career sites, through the REST resources that their own pages call.

The resources (recruitingCEJobRequisitions and recruitingCEJobRequisitionDetails) are listed in Oracle's REST API for HCM.
On 30 December 2026 no host checked had a robots.txt (HTTP 404).
company: host is the Oracle host, site the site number or name in the address, careers the employer's own
address for the site if it has one, such as careers.ti.com/en/sites/CX.
"""
import re
from urllib.parse import quote

from ..http import FetchError
from ..util import html_to_text
from .eightfold import paged

PAGE = 100
MAX_PAGES = 100
SECTIONS = ("ExternalDescriptionStr", "ExternalResponsibilitiesStr", "ExternalQualificationsStr", "CorporateDescriptionStr")


def company_key(company):
    return f"{company['host']}.{company['site']}".lower()


def home(company):
    return f"https://{company['host']}/hcmUI/CandidateExperience/en/sites/{company['site']}"


def _api(company, resource, expand, finder):
    return f"https://{company['host']}/hcmRestApi/resources/latest/{resource}?onlyData=true&expand={expand}&finder={finder}"


def _url(company, ext_id):
    base = f"https://{company['careers']}" if company.get("careers") else home(company)
    return f"{base}/job/{quote(ext_id)}"


def _row(item, company):
    ext_id, others = str(item["Id"]), item.get("secondaryLocations") or []
    places = [item.get("PrimaryLocation"), *(p.get("Name") for p in others)]
    codes = [item.get("PrimaryLocationCountry"), *(p.get("CountryCode") for p in others)]
    return {
        "ext_id": ext_id,
        "title": item["Title"].strip(),
        "url": _url(company, ext_id),
        "path": ext_id,
        "locations": list(dict.fromkeys(p for p in places if p)),
        "country_codes": list(dict.fromkeys(c for c in codes if c)),
        "posted_at": (item.get("PostedDate") or item.get("ExternalPostedStartDate") or "")[:10] or None,
        "description": None,
        "work_mode": re.sub("^ORA_", "", item.get("WorkplaceTypeCode") or "") or None,
    }


def fetch(company, http, config=None):
    def read(offset):
        data = http.get(_api(company, "recruitingCEJobRequisitions", "requisitionList.secondaryLocations",
                             f"findReqs;siteNumber={company['site']},facetsList=NONE,limit={PAGE},offset={offset},sortBy=POSTING_DATES_DESC"))
        try:
            result = data["items"][0]
            rows = result["requisitionList"]
            return [_row(item, company) for item in rows], len(rows), int(result["TotalJobsCount"])
        except (AttributeError, IndexError, KeyError, TypeError, ValueError):
            raise FetchError(f"{company['host']}: the job list has an unexpected format") from None

    return paged(read, (config or {}).get("max_pages", MAX_PAGES))


def describe(company, http, path):
    data = http.get(_api(company, "recruitingCEJobRequisitionDetails", "all", f"ById;Id=%22{quote(path)}%22,siteNumber={company['site']}"))
    try:
        if not data["items"]:
            raise FetchError(f"{company['host']}: job {path} is no longer listed", 404)
        item = data["items"][0]
        row = _row(item, company)
        text = "\n".join(t for t in (html_to_text(item.get(k)) for k in SECTIONS) if t)
    except (AttributeError, KeyError, TypeError):
        raise FetchError(f"{company['host']}: the job has an unexpected format") from None
    return {**{k: row[k] for k in ("title", "url", "locations", "country_codes", "posted_at", "work_mode")}, "description": text, "open": True}
