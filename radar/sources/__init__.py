"""Source adapters.

Each adapter's fetch() returns (jobs, complete). `complete` is False when the feed was
truncated, so a job missing from it is not proof that the job is gone.
A raw job is a dict: ext_id, title, url, locations, country_codes, posted_at, description, path.
"""
from . import ashby, greenhouse, lever, workday

ADAPTERS = {"greenhouse": greenhouse, "workday": workday, "lever": lever, "ashby": ashby}


def company_id(company):
    if company["source"] == "workday":
        return f"workday-{company['tenant']}-{company['site']}".lower()
    return f"{company['source']}-{company['slug']}".lower()
