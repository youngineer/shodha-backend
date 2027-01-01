"""Merge the same job seen through different sources."""
import re
from urllib.parse import parse_qsl, urlencode, urlsplit

_SUFFIX = re.compile(
    r"\b(?:inc|incorporated|llc|ltd|limited|corp|corporation|co|company|pte|pty|plc|gmbh|ag|bv|b v|nv|sa|kk|k k|sdn bhd|sdn|bhd|holdings?|group|"
    r"semiconductors?|technolog(?:y|ies)|trading|international|asia pacific|singapore|malaysia|australia|japan|taiwan|india|hong kong|korea|m)\b")


def norm_company(name):
    text = re.sub(r"[^\w\s]", " ", (name or "").lower())
    short = re.sub(r"\s+", " ", _SUFFIX.sub(" ", text)).strip()
    return short or re.sub(r"\s+", " ", text).strip()


def norm_title(title):
    text = (title or "").lower().replace("sr.", "senior").replace("jr.", "junior")
    text = re.sub(r"\((?:m/w/d|f/m/d|m/f/d|all genders?)[^)]*\)", " ", text)
    text = re.sub(r"\bsr\b", "senior", re.sub(r"\bjr\b", "junior", text))
    return " ".join(sorted(re.sub(r"[^\w+#]+", " ", text).split()))


# Parameters that say where a visitor came from or how the page opens. Every other one may be what tells two jobs apart.
_TRACKING = re.compile(r"utm_\w+|gh_src|lever-(?:source|origin)|gclid|fbclid|source|src|usp|apply|_pc", re.I)
_SECTION = re.compile(r"(?:[\W_]|apply|application|form|open|current|all|our|jobs?|roles?|positions?|openings?|vacanc(?:y|ies)|careers?|hiring|join|us|top|main|content)*", re.I)


def _address(url):
    """(parts, query, fragment) of a web address without tracking and page sections, or None for an email address and the like."""
    parts = urlsplit(url or "")
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    query = sorted((k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not _TRACKING.fullmatch(k) and (k != "ref" or re.search(r"\d", v)))  # ref=JR-12 is a job
    return parts, query, "" if _SECTION.fullmatch(parts.fragment) else parts.fragment


def norm_url(url):
    """The address in one spelling, with everything that may identify the job. Empty when it is no web address."""
    if not (address := _address(url)):
        return ""
    parts, query, fragment = address
    greenhouse = next((v for k, v in query if k == "gh_jid" and v.isdigit()), None)
    if greenhouse:
        return f"gh_jid={greenhouse}"  # employers show every Greenhouse job on one page, told apart by this number
    path = re.sub(r"/(?:apply|application|job-boards|en-US)\b", "", parts.path, flags=re.I).rstrip("/").lower()
    return parts.hostname.removeprefix("www.") + path + (f"?{urlencode(query)}" if query else "") + (f"#{fragment}" if fragment else "")


def _posting_ids(url):
    """Long ids that identify a posting on any host, such as Greenhouse numbers and UUIDs."""
    if not (address := _address(url)):
        return set()
    parts, query, fragment = address
    text = " ".join([parts.hostname, parts.path, *(f"{k}={v}" for k, v in query if "department" not in k.lower()), fragment]).lower()
    return set(re.findall(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}|(?<!\d)\d{7,}(?!\d)", text))


def _same_posting(job, other):
    """Whether two listings with one address are one posting. Job boards also link to a form or a careers page that is for every job.

    An employer's own feed has an address for each job. Two job boards have to agree on the job too, except for two posts on
    Hacker News: there one post names all roles of an employer, in other words each month.
    """
    if job["source"] not in AGGREGATORS or other["source"] not in AGGREGATORS:
        return True
    if norm_company(job["company"]) != norm_company(other["company"]):
        return False
    return (job["source"] == other["source"] == "hackernews" and job["company"] != UNKNOWN_EMPLOYER) or norm_title(job["title"]) == norm_title(other["title"])


def _same_place(a, b):
    if not a.get("country") or not b.get("country"):
        return True
    if not set(a["countries"]) & set(b["countries"]):
        return False
    return not a.get("city") or not b.get("city") or a["city"] == b["city"] or len(a["locations"]) > 1 or len(b["locations"]) > 1


UNKNOWN_EMPLOYER = "Unknown employer"  # what JSearch jobs without a company name are saved with
AGGREGATORS = ("a16z", "tokyodev", "hackernews", "jsearch")  # they repeat jobs from employers' own feeds. The better one comes first
_RANK = {name: n for n, name in enumerate(AGGREGATORS, 1)}
_PAY = ("salary_raw", "salary_min", "salary_max", "salary_currency", "salary_period", "salary_usd_annual_est")


def _fold(kept, copy):
    """Add what the second listing knows and the first does not. The employer's own feed is never overruled."""
    kept["sources"] = sorted(set(kept["sources"]) | {copy["source"]})
    kept["also"] = [*kept.get("also", []), copy["id"], *copy.get("also", [])]
    kept["first_seen"] = min(kept["first_seen"], copy["first_seen"])
    tags = [*(kept.get("investor_tags") or []), *(copy.get("investor_tags") or [])]
    kept["investor_tags"] = list(dict.fromkeys(tags))
    if not kept.get("salary_raw") and copy.get("salary_raw"):
        kept.update({k: copy.get(k) for k in _PAY})
    if kept.get("work_mode", "Unspecified") == "Unspecified" and copy.get("work_mode", "Unspecified") != "Unspecified":
        kept.update({k: copy.get(k) for k in ("work_mode", "work_mode_basis", "remote_scope")})
    if kept["source"] in AGGREGATORS and kept.get("closed_at") and copy.get("closed_at"):  # it was open until the last copy went
        for name in ("closed_at", "last_seen"):
            kept[name] = max(kept.get(name) or "", copy.get(name) or "") or None
    for name in ("company_type", "batch", "about", "posted_at"):
        if not kept.get(name) and copy.get(name):
            kept[name] = copy[name]


def listing_keys(job):
    """What identifies one posting wherever it is listed."""
    return _posting_ids(job["url"]) | ({norm_url(job["url"])} - {""})


def requisition(job):
    """The employer's own number for the opening, or None when it is too short to tell openings apart."""
    number = job.get("req_id") or (job["id"].split(":", 1)[-1] if job["source"] == "workday" else "")
    number = re.sub(r"[^A-Z0-9]", "", re.sub(r"-\d{1,2}$", "", str(number).upper()))  # Workday adds -1 when it posts a requisition again
    return number if len(re.findall(r"\d", number)) >= 4 else None


def _feed(job):
    return job["id"].split(":", 1)[0]


def _last_up(job):
    """When a listing was last known to be up. closed_at can be weeks later, because closing waits for days without the job."""
    if not job.get("closed_at"):
        return "9"
    return f"{job['last_seen']}T23:59:59Z" if job.get("last_seen") else job["closed_at"]


def _overlap(a, b):
    """Whether both listings were up at the same time. The same title at another time is a new opening."""
    return a["first_seen"] <= _last_up(b) and b["first_seen"] <= _last_up(a)


class Listings:
    """Jobs that can be looked up by URL, posting id, or company and title."""

    def __init__(self, jobs=()):
        self.by_url, self.by_posting, self.by_name, self.by_number = {}, {}, {}, {}
        for job in jobs:
            self.add(job)

    @staticmethod
    def _name(job):
        return norm_company(job["company"]), norm_title(job["title"])

    def add(self, job):
        if url := norm_url(job["url"]):
            self.by_url.setdefault(url, []).append(job)
        for posting in _posting_ids(job["url"]):
            self.by_posting.setdefault(posting, []).append(job)
        self.by_name.setdefault(self._name(job), []).append(job)
        if number := requisition(job):
            self.by_number.setdefault((norm_company(job["company"]), number), []).append(job)

    def same_opening(self, job):
        """The same opening in another feed of the same employer: the same requisition number or address, never just a like title."""
        company = norm_company(job["company"])
        there = [k for k in self.by_url.get(norm_url(job["url"]), []) if norm_company(k["company"]) == company]
        if len({norm_title(k["title"]) for k in there}) > 1:  # a page for several jobs
            there = [k for k in there if norm_title(k["title"]) == norm_title(job["title"])]
        same = [*self.by_number.get((company, requisition(job)), []), *there]
        return next((k for k in same if _feed(k) != _feed(job) and k["source"] not in AGGREGATORS and _overlap(k, job)), None)

    def linked(self, job):
        """A listing of the same posting: the same posting id, or an address that stands for one job. Or None."""
        same = next((k for p in sorted(_posting_ids(job["url"])) for k in self.by_posting.get(p, [])), None)
        if same:
            return same
        there = [k for k in self.by_url.get(norm_url(job["url"]), []) if _same_posting(job, k)]
        titles = {norm_title(k["title"]) for k in there if k["source"] not in AGGREGATORS}
        if len(titles) > 1:  # an employer that gives one address for several jobs
            there = [k for k in there if norm_title(k["title"]) == norm_title(job["title"])]
        return there[0] if there else None

    def named(self, job, used=()):
        """A listing with the same company, title and place at the same time, or None. Ids in `used` are passed over."""
        if job["company"] == UNKNOWN_EMPLOYER:
            return None
        return next((k for k in self.by_name.get(self._name(job), []) if k["id"] not in used and _same_place(k, job) and _overlap(k, job)
                     and (job["source"] != "a16z" or k["source"] != "a16z")), None)


def _ranked(jobs):
    """The order of merging: a listing can only be folded into one before it."""
    return sorted(jobs, key=lambda j: (_RANK.get(j["source"], 0), not j.get("direct_link", True), j["first_seen"], j["id"]))


def merge(jobs):
    """Return the jobs with cross-source duplicates folded in.

    Employer feeds win over aggregators, and among copies a direct employer link wins. Pay, work mode and investor tags are
    kept from whichever listing has them.
    Two postings from the same employer feed are never merged: they are separate openings. Two feeds of one employer are
    merged only on the requisition number or the address.
    """
    kept, listings = [], Listings()
    for job in _ranked(jobs):
        match = (listings.linked(job) or listings.named(job)) if job["source"] in AGGREGATORS else listings.same_opening(job)
        if match:
            _fold(match, job)
            continue
        job = {**job, "sources": [job["source"]]}
        kept.append(job)
        listings.add(job)
    return kept


def merge_closed(closed, still_open):
    """Closed jobs with their copies folded in, without aggregator copies of jobs that are still open.

    `still_open` is the merged list of open jobs. A job the employer has closed always stays: an aggregator that still lists
    it is only late.
    """
    listings, used, kept = Listings(still_open), set(), []
    # Copies that link to an open job go first, or they could be folded into another closed opening with the same title.
    for job in merge([j for j in closed if j["source"] not in AGGREGATORS or not listings.linked(j)]):
        # a16z lists each opening once, so there an open job stands for one closed copy and not for all with its title.
        twin = listings.named(job, used if job["source"] == "a16z" else ()) if job["source"] in AGGREGATORS else None
        if not twin:
            kept.append(job)
        elif job["source"] == "a16z":
            used.add(twin["id"])
    return kept


def once_hidden(jobs):
    """Ids of the listings on job boards that were hidden behind another one until January 2027, when addresses were compared
    without their query and email addresses counted too. `jobs` is the merged list. Used once, see alerts.Outbox."""
    shown, hidden = set(), set()
    for job in _ranked(jobs):
        parts = urlsplit(job["url"] or "")
        if re.search(r"\bgh_jid=\d", parts.query):
            continue
        path = re.sub(r"/(?:apply|application|job-boards|en-US)\b", "", parts.path, flags=re.I).rstrip("/").lower()
        address = (parts.hostname or "").removeprefix("www.") + path
        if path and address in shown and job["source"] in AGGREGATORS:
            hidden.add(job["id"])
        elif path:
            shown.add(address)
    return hidden
