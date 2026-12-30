"""Source adapters.

Each adapter's fetch() returns (jobs, complete). `complete` is False when the feed was
truncated, so a job missing from it is not proof that the job is gone.
A raw job is a dict: ext_id, title, url, locations, country_codes, posted_at, description, path.
Where the feed states them it also has work_mode (the feed's own word) and salary (a record from pay.make).

Adapters with a describe() list jobs without their text. The pipeline then asks for the text of relevant titles only.
"""
from urllib.parse import urlsplit

from . import (ashby, avature, bamboohr, breezy, bytedance, careersgov, eightfold, google, grab, greenhouse, hackernews, jazzhr, jobvite, lever, oracle,
               personio, phenom, recruitee, shopee, sitemap, smartrecruiters, successfactors, taleo, teamtailor, tokyodev, workable, workday)

LISTED_IN_STEPS = ("workday", "eightfold")  # their fetch() takes a tenants.Board and continues where the last run stopped

ADAPTERS = {"greenhouse": greenhouse, "workday": workday, "lever": lever, "ashby": ashby,
            "smartrecruiters": smartrecruiters, "successfactors": successfactors}
_NEWER = (avature, bamboohr, breezy, bytedance, careersgov, eightfold, google, grab, hackernews, jazzhr, jobvite, oracle, personio, phenom, recruitee, shopee,
          sitemap, taleo, teamtailor, tokyodev, workable)  # these name their own id and host
ADAPTERS.update((module.__name__.rsplit(".", 1)[-1], module) for module in _NEWER)


def company_id(company):
    if company["source"] == "workday":
        return f"workday-{company['tenant']}-{company['site']}".lower()
    if company["source"] == "successfactors":
        return "-".join(p for p in ("successfactors", company["host"], company.get("path")) if p).lower()
    adapter = ADAPTERS[company["source"]]
    key = adapter.company_key(company) if adapter in _NEWER else company["slug"]
    return f"{company['source']}-{key}".lower()


def api_url(company):
    """An address on the host this company is read from. Companies on the same host are read one after the other."""
    source = company["source"]
    if ADAPTERS[source] in _NEWER:
        return ADAPTERS[source].home(company)
    if source == "workday":
        return workday.site_url(company)
    if source == "successfactors":
        return f"https://{company['host']}/"
    if source == "lever":
        return f"https://{lever.HOSTS[company.get('instance', 'global')]}/"
    return {"greenhouse": "https://boards-api.greenhouse.io/", "ashby": "https://api.ashbyhq.com/",
            "smartrecruiters": "https://api.smartrecruiters.com/"}[source]


def platforms(companies):
    """{host: platform} for employers that use a domain of their own on a platform that counts all our requests together."""
    return {urlsplit(api_url(x)).hostname: x["source"] for x in companies if x["source"] == "eightfold"}
