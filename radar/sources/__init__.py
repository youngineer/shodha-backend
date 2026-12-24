"""Source adapters.

Each adapter's fetch() returns (jobs, complete). `complete` is False when the feed was
truncated, so a job missing from it is not proof that the job is gone.
A raw job is a dict: ext_id, title, url, locations, country_codes, posted_at, description, path.
Where the feed states them it also has work_mode (the feed's own word) and salary (a record from pay.make).

Adapters with a describe() list jobs without their text. The pipeline then asks for the text of relevant titles only.
"""
from . import ashby, greenhouse, lever, smartrecruiters, successfactors, workday

ADAPTERS = {"greenhouse": greenhouse, "workday": workday, "lever": lever, "ashby": ashby,
            "smartrecruiters": smartrecruiters, "successfactors": successfactors}


def company_id(company):
    if company["source"] == "workday":
        return f"workday-{company['tenant']}-{company['site']}".lower()
    if company["source"] == "successfactors":
        return "-".join(p for p in ("successfactors", company["host"], company.get("path")) if p).lower()
    return f"{company['source']}-{company['slug']}".lower()


def api_url(company):
    """An address on the host this company is read from. Companies on the same host are read one after the other."""
    source = company["source"]
    if source == "workday":
        return workday.site_url(company)
    if source == "successfactors":
        return f"https://{company['host']}/"
    if source == "lever":
        return f"https://{lever.HOSTS[company.get('instance', 'global')]}/"
    return {"greenhouse": "https://boards-api.greenhouse.io/", "ashby": "https://api.ashbyhq.com/",
            "smartrecruiters": "https://api.smartrecruiters.com/"}[source]
