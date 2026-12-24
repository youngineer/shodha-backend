"""The words of the Telegram alerts. notify.py decides what to send and sends it.

Every fact comes from the job's own data. A missing fact is left out, never guessed.
"""
import html
import re
import unicodedata
import zlib
from datetime import datetime
from urllib.parse import quote, urlsplit

from .marks import site_url
from .util import make_excerpt

LIMIT = 4096  # Telegram's limit, counted in UTF-16 units after the tags are read
OPENING_ROOM = 700  # kept free in every message for the opening, headings and "more" lines
HARDWARE = ("FPGA/RTL", "ASIC/Verification", "Embedded/Firmware")
HEADINGS = {"hardware": "FPGA and hardware", "software": "Software"}
NUMBERS = ("no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine")
SCOPES = {"Global": " from anywhere", "APAC": " from Asia-Pacific", "Country-Restricted": " from certain countries only"}
KEPT = "!*'()"  # what encodeURIComponent leaves alone and quote() does not
DEGREES = {"phd": "a PhD", "master": "a master's", "bachelor": "a bachelor's"}


def clean(value, limit):
    """Text from a stranger's posting, made safe to put in a message. Cut before escaping, so an entity is never cut in half."""
    text = re.sub(r"\s+", " ", str(value or "")).replace("\u2014", "-")
    text = "".join(ch for ch in text if ord(ch) < 0x1F000 and ch != "\ufe0f" and unicodedata.category(ch) not in ("So", "Cc", "Cf", "Co", "Cs", "Cn"))
    return html.escape(make_excerpt(re.sub(r" +", " ", text), limit))


def link(url, label):
    """A link around text that is already escaped, or only the text when the address is not a normal web address."""
    url = str(url or "")
    try:
        parts = urlsplit(url)
        good = parts.scheme in ("http", "https") and parts.hostname and not re.search(r"[\s\x00-\x1f]", url) and len(url) <= 2000
    except ValueError:
        good = False
    return f'<a href="{html.escape(url)}">{label}</a>' if good else label


def length(text):
    """Characters as Telegram counts them."""
    return len(html.unescape(re.sub(r"<[^>]*>", "", text)).encode("utf-16-le")) // 2


def readable(text):
    """A message as plain text for the terminal, with the address after each link."""
    return html.unescape(re.sub(r"<[^>]*>", "", re.sub(r'<a href="([^"]*)">(.*?)</a>', r"\2 [\1]", text)))


def group(job):
    return "hardware" if job.get("track") in HARDWARE else "software"


def number(n):
    return NUMBERS[n] if n < len(NUMBERS) else str(n)


def _capital(text):
    return text[:1].upper() + text[1:]


def _choose(seed, salt, options):
    """The same run always reads the same, and different runs read differently."""
    return options[zlib.crc32(f"{salt}|{seed}".encode()) % len(options)]


# Facts of one job

def _place(job):
    names = list(dict.fromkeys(clean(p, 60) for p in (job.get("city"), job.get("country")) if p)) or (["Asia-Pacific"] if job.get("region") == "APAC" else [])
    more = len(job.get("countries") or []) - 1
    return ", ".join(names) + (f" and {number(more)} more {'country' if more == 1 else 'countries'}" if names and more > 0 else "")


def _where(job):
    mode = job.get("work_mode") if job.get("work_mode") in ("On-site", "Hybrid", "Remote") else ""
    return " · ".join(p for p in (clean(job.get("company"), 60), _place(job), mode + (SCOPES.get(job.get("remote_scope"), "") if mode == "Remote" else "")) if p)


def _years(job):
    years, by_degree = job.get("min_years"), {k: v for k, v in (job.get("years_by_degree") or {}).items() if k in DEGREES and isinstance(v, int)}
    if len(set(by_degree.values())) > 1:
        return "asks for " + " or ".join(f"{v}+ years with {DEGREES[k]}" for k, v in sorted(by_degree.items(), key=lambda item: item[1]))
    return "" if years is None else "open to people with no experience yet" if years == 0 else f"asks for {years}+ year{'s' if years != 1 else ''}"


def _confirmed(job):
    return job.get("region") != "India" and (job.get("visa_path") or {"Yes": "confirmed"}.get(job.get("visa"))) == "confirmed"


def _visa(job):
    """What the posting says about a visa, or our estimate, which always says that it is one."""
    path = job.get("visa_path") or {"Yes": "confirmed", "No": "no"}.get(job.get("visa"))
    if job.get("region") == "India" and path in (None, "confirmed", "no"):
        path = "home"
    route = clean(job.get("visa_route"), 60)
    return {
        "confirmed": "the posting offers visa support",
        "no": "the posting rules out visa support",
        "home": "it is in India, so you need no visa",
        "likely": f"the pay looks high enough for the {route or 'work visa'} (estimate)",
        "below": f"the pay looks too low for the {route or 'work visa'} (estimate)",
        "possible": f"the {route} could be a way in (estimate)" if route else "",
    }.get(path, "")


def _pay(job):
    """The posting's own words, plus US dollars when they are in another currency or not per year."""
    raw, *extras = [p.strip() for p in str(job.get("salary_raw") or "").split("•")]
    if not raw:
        return ""
    usd, notes = job.get("salary_usd_annual_est"), "".join(f", {clean(e, 40).lower()}" for e in extras if e)
    if not usd or job.get("salary_currency") == "USD" and job.get("salary_period") == "yearly":
        return clean(raw, 100) + notes
    ranged = job.get("salary_min") and job.get("salary_max") and job["salary_min"] != job["salary_max"]
    return f"{clean(raw, 100)} ({'midpoint ' if ranged else ''}about US${round(usd / 1000)}K a year){notes}"


def _living(job):
    if not job.get("value_tier"):
        return ""
    points, place = job.get("value_points"), clean(job.get("living_place"), 60).removesuffix(" average")
    left = "" if points is None else ": the pay may not cover them" if points <= 0 else f": about {round(points)} of every 100 earned after tax stay with you"
    return f"rates {clean(job['value_tier'], 20)} against living costs{f' in {place}' if place else ''}{left} (estimate)"


def job_block(job):
    pay, living = _pay(job), _living(job)
    asks = [_capital(p) + "." for p in (_years(job), _visa(job)) if p]
    lines = (link(job.get("url"), clean(job.get("title"), 120) or "Untitled role"), _where(job), " ".join(asks), f"Pay: {pay}" if pay else "", _capital(living) if pay else "")
    return "\n".join(line for line in lines if line)


# The opening

def _noun(jobs):
    kinds = {j.get("track") == "FPGA/RTL" for j in jobs}
    if group(jobs[0]) == "software":
        return "software"
    return "FPGA and hardware" if len(kinds) > 1 else "hardware" if kinds == {False} else "FPGA" if all("fpga" in str(j.get("title")).lower() for j in jobs) else "FPGA/RTL"


def _facts(job):
    """What is worth a mention in the opening, most important first: (for one job, for several)."""
    city = clean(job.get("city") or job.get("country"), 60)
    return [words for true, words in (
        (job.get("region") == "APAC" and city, (f"is in {city}", f"are in {city}")),
        (_confirmed(job), ("offers visa support", "offer visa support")),
        (job.get("value_tier") == "Best", ("has pay that rates Best against living costs", "have pay that rates Best against living costs")),
        (job.get("value_tier") == "High", ("has pay that rates High against living costs", "have pay that rates High against living costs")),
        (job.get("salary_raw"), ("has its pay on the page", "have their pay on the page")),
        (job.get("min_years") == 0, ("is open to people with no experience yet", "are open to people with no experience yet")),
    ) if true][:2]


def _highlight(jobs):
    """The best thing the data says about these jobs, or nothing."""
    total = len(jobs)
    if total > 5:  # one job says little about a long list, so count
        said = []
        for true, one, many in ((lambda j: j.get("region") == "APAC", "is in Asia-Pacific", "are in Asia-Pacific"), (_confirmed, "offers visa support", "offer visa support"),
                                (lambda j: j.get("value_tier") == "Best", "rates Best on pay against living costs", "rate Best on pay against living costs"),
                                (lambda j: j.get("salary_raw"), "has its pay on the page", "have their pay on the page")):
            count = sum(bool(true(j)) for j in jobs)
            if count:
                said.append(f"{'all' if count == total else number(count)} {one if count == 1 else many}")
        return " and ".join(said[:2])
    star = max(jobs, key=lambda j: (j.get("region") == "APAC", _confirmed(j), {"Best": 2, "High": 1}.get(j.get("value_tier"), 0), bool(j.get("salary_raw")), j.get("score") or 0))
    facts = _facts(star)
    count = sum(_facts(j) == facts for j in jobs)
    who = "it" if total == 1 else "both" if count == total == 2 else f"all {number(total)}" if count == total else number(count)
    return f"{who} {' and '.join(words[count > 1] for words in facts)}" if facts else ""


def opening(fresh, pick, seed):
    """Two to four sentences from the run's real numbers. Hardware goes first, because it is rarer."""
    groups = {name: [j for j in fresh if group(j) == name] for name in HEADINGS}
    lead = groups["hardware"] or groups["software"]
    n, noun, best = len(lead), _noun(lead), _highlight(lead)
    roles = f"{number(n)} new {noun} role{'s' if n != 1 else ''}"
    first = _choose(seed, "first", [f"{_capital(roles)} just landed", f"Fresh in: {roles}", f"There you go, {roles}"] + ([f"Good news, {roles} came in"] if best else []))
    alone = bool(pick) and len(fresh) == 1 and fresh[0] is pick
    if alone:
        best = f"{best}, and it goes straight to the top of your list" if best else "it goes straight to the top of your list"
    said = [first + (f". {_capital(best)}." if best and n == 1 else f", and {best}." if best else ".")]
    if groups["hardware"] and groups["software"]:
        more, apac = len(groups["software"]), sum(j.get("region") == "APAC" for j in groups["software"])
        near = "" if not apac else f", in {clean(groups['software'][0].get('city') or groups['software'][0].get('country') or 'Asia-Pacific', 60)}" if more == 1 else f", {'both' if more == 2 else 'all'} in Asia-Pacific" if apac == more else f", {number(apac)} of them in Asia-Pacific"
        said.append(f"Software adds {number(more)} more{near}.")
    elif groups["hardware"]:
        said.append(_choose(seed, "quiet", ["Nothing new in software this time.", "Software was quiet this time."]))
    else:
        said.append(_choose(seed, "quiet", ["Nothing new for FPGA or hardware this time.", "FPGA and hardware were quiet this time."]))
    if alone:
        pass  # the pick follows in the same message
    elif pick and any(j is pick for j in fresh):
        said.append("The strongest of them is your top pick, so it gets its own message.")
    elif n > 1 and (offers := sum(map(_confirmed, lead))) and offers == sum(map(_confirmed, lead[:5])):  # only when the message shows them
        said.append(f"Start with the one{'s that offer' if offers > 1 else ' that offers'} visa support, and go for it!")
    else:
        said.append(_choose(seed, "last", ["If it sounds like you, go for it!", "Have a look while you have a minute."] if len(fresh) == 1 else
                            ["If one of these sounds like you, go for it!", "Pick the one you like most and send an application today.", "Start at the top and see which one you want."]))
    return " ".join(said)


# Messages with new jobs

def _batches(blocks, size):
    """Groups of at most `size` jobs that fit in one message. A job is never split."""
    out = []
    for block in blocks:
        if out and len(out[-1]) < size and length("\n\n".join([*out[-1], block])) <= LIMIT - OPENING_ROOM:
            out[-1].append(block)
        else:
            out.append([block])
    return out


def _section(name, shown, left, settings, first=True):
    title = HEADINGS[name] if first else "More software" if name == "software" else "More FPGA and hardware"
    more = [f"And {left} more {name} role{'s' if left != 1 else ''} {link(f'{site_url(settings)}/#jobs', 'on the page')}."] if left else []
    return "\n\n".join([f"<b>{title}</b>", *shown, *more])


def job_messages(fresh, pick, settings, slots):
    """New jobs in at most `slots` messages. `pick` has its own message, so it is not listed here.

    A small run is one message. Otherwise each track has its own, and gets a second one only when a message is left over, so
    many software jobs never push out a few hardware jobs.
    """
    config, size = settings["telegram"], settings["telegram"]["jobs_per_message"]
    blocks = {name: [job_block(j) for j in fresh if group(j) == name and j is not pick] for name in HEADINGS}
    blocks = {name: found for name, found in blocks.items() if found}
    if not blocks:
        return []

    def together(count):
        return "\n\n".join(_section(name, found[:count], len(found[count:]), settings) for name, found in blocks.items())

    fits = lambda text: length(text) <= LIMIT - OPENING_ROOM  # noqa: E731
    if sum(map(len, blocks.values())) <= size and fits(together(size)):
        return [together(size)]
    if slots < len(blocks):
        return [next((text for count in range(max(1, size // len(blocks)), 1, -1) if fits(text := together(count))), together(1))]
    batches = {name: _batches(found, size) for name, found in blocks.items()}
    given = dict.fromkeys(batches, 1)
    for turn in range(2, config["messages_per_track"] + 1):
        for name in batches:
            if sum(given.values()) < slots and len(batches[name]) >= turn:
                given[name] = turn
    return [_section(name, part, sum(map(len, parts[given[name]:])) if i == given[name] - 1 else 0, settings, i == 0)
            for name, parts in batches.items() for i, part in enumerate(parts[:given[name]])]


# The pick

def _day(stamp):
    day = datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ")
    return f"{day.day} {day:%b}"


def pick_message(job, settings, now, seed, score_max=None, saved=False, new=False, since=None, repeat=False):
    """The one job to apply to next. `since` is when it was first sent as the pick, `repeat` leaves out what an earlier message said."""
    kind = "software" if group(job) == "software" else clean(job.get("track"), 40)
    score = f", scored {job['score']} of {score_max} for you" if score_max and job.get("score") is not None else ""
    said = [_capital(" ".join(p for p in (f"{kind} work", "in Asia-Pacific" if job.get("region") == "APAC" else "", f"that {_years(job)}" if _years(job).startswith("asks") else _years(job)) if p)) + score + "."]
    visa, evidence = _visa(job), clean(str(job.get("visa_evidence") or "").lstrip("-•* "), 160).rstrip(".")
    if visa:
        said.append(_capital(visa) + (f': "{evidence}".' if evidence and _confirmed(job) and not repeat else "."))
    pay, living = _pay(job), _living(job)
    facts = [f"Pay: {pay}" if pay else "", _capital(living) if pay else ""]
    work, skills = clean(job.get("summary"), 220), [clean(s, 40) for s in (job.get("skills") or [])[:5]]
    if not work and skills:
        said.append(f"The posting names {' and '.join(p for p in (', '.join(skills[:-1]), skills[-1]) if p)}.")
    # Some notes only say that the job matches the reader, which tells the reader nothing.
    note = "" if re.search(r"\breader\b|^(?:matches|fits)\b", str(job.get("fit_reason") or ""), re.I) else clean(job.get("fit_reason"), 200)
    details = [] if repeat else [f"The work: {work}" if work else "", f"{'Check this first: ' if job.get('fit') == 'Weak' else ''}{note}" if note else ""]

    status = ["You saved this one." if saved else ""]
    if new:
        status.append("New in this run.")
    elif since:
        status.append("Still your best open match." if since[:10] == now.strftime("%Y-%m-%d") else f"Your top pick since {_day(since)}, and still open.")
    apply = link(job.get("url"), "Open the posting")
    tip = " Put the project closest to this job at the top of your CV." if job.get("min_years") and not repeat else ""
    nudge = _choose(seed, "nudge", ["Apply to this one today.", "Give this one your next free hour and send it today.", "Make this the application you send today.", "Today is a good day to get this one sent."])
    page = link(f"{site_url(settings)}/#jobs/{quote(str(job.get('id') or ''), safe=KEPT)}", "on your page")
    parts = (
        f"<b>{_choose(seed, 'heading', ['Your best match without an application', 'Top of your list, not applied to yet', 'The one to apply to next'])}</b>",
        "\n".join(p for p in (link(job.get("url"), clean(job.get("title"), 120) or "Untitled role"), _where(job), " ".join(s for s in status if s)) if p),
        "\n".join(p for p in (" ".join(s for s in said if s), *facts, *details) if p),
        f"{nudge}{tip} {apply}",
        f"Already applied, or not for you? Mark it Applied or Hide {page}, and the next one takes its place.",
    )
    return "\n\n".join(parts)
