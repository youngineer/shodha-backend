"""ByteDance, through the public job search joinbytedance.com calls (jobs.bytedance.com/api/v1/public/supplier). Not documented.

robots.txt of jobs.bytedance.com, 30 December 2026: only /referral is disallowed. joinbytedance.com has none (404).
TikTok has its own copy at lifeattiktok.com, which links TikTok's terms of service. Those forbid crawling, so it is not read.
"""
from ..http import FetchError
from .listing import Listing

API = "https://jobs.bytedance.com/api/v1/public/supplier/search/job/posts"
PAGE = 100
COUNTRIES = {"Singapore": "SG", "United States of America": "US", "United States": "US", "China": "CN", "China Mainland": "CN", "Japan": "JP", "Australia": "AU",
             "United Kingdom": "GB", "Ireland": "IE", "Malaysia": "MY", "South Korea": "KR", "Korea": "KR", "Hong Kong": "HK", "Taiwan": "TW", "India": "IN", "Germany": "DE",
             "Canada": "CA", "Brazil": "BR", "Indonesia": "ID", "Thailand": "TH", "Vietnam": "VN", "Philippines": "PH", "United Arab Emirates": "AE"}


def company_key(company):
    return "bytedance"


def home(company):
    return "https://jobs.bytedance.com/"


def _place(city):
    names, country = [], None
    while city:
        name = city.get("en_name") or city.get("name") or ""
        if name and name not in names:
            names.append(name)
        country, city = name, city.get("parent")
    return ", ".join(names), COUNTRIES.get(country)


def _job(item):
    place, code = _place(item.get("city_info"))
    return {
        "ext_id": str(item["id"]), "title": item["title"].strip(), "url": f"https://joinbytedance.com/search/{item['id']}",
        "locations": [place] if place else [], "country_codes": [code] if code else [], "posted_at": None,
        "description": "\n".join(t.strip() for t in (item.get("description"), item.get("requirement")) if t), "req_id": item.get("code"),
    }


def fetch(company, http, config=None):
    jobs, total = {}, 0
    for page in range((config or {}).get("max_pages", 60)):
        body = {"recruitment_id_list": [], "job_category_id_list": [], "subject_id_list": [], "location_code_list": [], "keyword": "",
                "limit": PAGE, "offset": page * PAGE}
        data = http.post(API, json=body, headers={"website-path": "en", "accept-language": "en-US"})
        try:
            if data["code"] != 0:
                raise FetchError(f"jobs.bytedance.com: the job search answered with code {data['code']}")
            total, items = int(data["data"]["count"]), data["data"]["job_post_list"] or []
            new = {j["ext_id"]: j for j in map(_job, items) if j["ext_id"] not in jobs}
        except (KeyError, TypeError, ValueError, AttributeError):
            raise FetchError("jobs.bytedance.com: unexpected answer from the job search") from None
        jobs.update(new)
        if len(jobs) >= total or not items:
            break
    return Listing(list(jobs.values()), len(jobs) >= total, total)
