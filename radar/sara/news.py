"""Recent, dated, linked public snippets about an employer: Tavily with a key, else Google News and Hacker News."""
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

import requests

from ..util import html_to_text, make_excerpt, redact

TAVILY = "https://api.tavily.com/search"
GOOGLE = "https://news.google.com/rss/search"
HN = "https://hn.algolia.com/api/v1/search"
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; job-radar/1.0)"}
TIMEOUT = (5, 10)
MAX_XML = 2_000_000
MAX_NEWS, MAX_INTERVIEW = 8, 2
ENOUGH = 3  # with fewer news items than this, the free sources are asked too
YEAR = timedelta(days=365)

SEARCH = {
    "fpga": "(FPGA OR chip OR hardware OR RTL OR silicon OR processor OR architecture)",
    "hft": "(trading OR latency OR technology OR FPGA OR infrastructure OR engineering)",
    "swe": "(engineering OR software OR infrastructure OR platform OR launches OR funding)",
}
_COMMON = r"engineer(?:s|ing)?|architectures?|open[- ]sourc\w*|benchmarks?|compilers?|latency|performance"
ENGINEERING = {track: re.compile(rf"\b(?:{_COMMON}|{words})\b", re.I) for track, words in {
    "fpga": r"fpgas?|chips?|chiplets?|hardware|rtl|silicon|risc-v|asics?|processors?|cpus?|gpus?|semiconductors?|accelerators?|verilog|tape-?outs?|\d+nm",
    "hft": r"fpgas?|trading (?:systems?|platforms?|technology|infrastructure)|infrastructure|c\+\+|hardware|networks?|microwave|colocation|exchange connectivity",
    "swe": r"backend|infrastructure|databases?|apis?|software|platforms?|cloud|distributed|kubernetes|sdk|scal(?:e|es|ing)|outages?|postmortem",
}.items()}

# "Acme shares its roadmap" is news, so "shares" only counts next to trading words.
STOCK = re.compile(r"\bshares (?:of|in|are|were|rise|rose|fall|fell|jump|drop|gain|surge|slide|slip|sink|tumble|climb|soar|plunge|up|down|trade|sold|bought)\w*\b"
                   r"|\b(?:buys?|sells?|sold|bought|acquires?|purchases?|\d[\d,.]*) (?:\w+ ){0,3}shares\b|\bprice target\b|\bstake in\b|\bstock price\b"
                   r"|\bstocks? (?:is |are )?(?:falls?|fell|rises?|rose|jumps?|drops?|gains?|surges?|slides?|sinks?|tumbles?|climbs?|soars?|plunges?|up|down)\b", re.I)
DEAL = re.compile(r"\b(?:rais(?:es?|ed|ing)|funding|series [a-h]|valuation|acqui(?:res?|red|ring|sitions?)|takeover|buyout|merger|ipo|invest\w*|to buy)\b", re.I)
JOB_AD = re.compile(r"\b(?:jobs|hiring|careers)\b", re.I)
JOB_NEWS = re.compile(r"\b(?:cuts?|cutting|layoffs?|slash\w*|creat\w*|adds?|adding|freezes?|los(?:e|es|t))\b", re.I)
JOB_HOSTS = re.compile(r"(?:^|\.)(?:linkedin|indeed|glassdoor|ziprecruiter|monster|simplyhired|dice|wellfound|builtin|greenhouse|lever|ashbyhq|myworkdayjobs"
                       r"|smartrecruiters|levels)\.\w+(?:\.\w+)?$", re.I)


class _Failed(Exception):
    """A source gave nothing usable. The message goes into the note, so it holds no URL and no exception text."""


def _call(send, *args, **kw):
    try:
        response = send(*args, timeout=TIMEOUT, **kw)
    except (requests.RequestException, ValueError, OSError) as exc:
        raise _Failed(type(exc).__name__) from None
    if response.status_code != 200:
        raise _Failed(f"HTTP {response.status_code}")
    return response


def _rows(response, field):
    try:
        rows = response.json()[field]
    except (ValueError, KeyError, TypeError):
        raise _Failed("unreadable answer") from None
    if not isinstance(rows, list):
        raise _Failed("unreadable answer")
    return [row for row in rows if isinstance(row, dict)]


def _when(value):
    """An aware UTC datetime from an RFC 2822 or ISO date, else None."""
    for parse in (parsedate_to_datetime, datetime.fromisoformat):
        try:
            found = parse(str(value or "").strip())
            return (found if found.tzinfo else found.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
        except (ValueError, TypeError, IndexError, OverflowError):
            continue
    return None


def _host(url):
    try:
        parts = urlsplit(str(url or "").strip())
        return (parts.hostname or "").removeprefix("www.") if parts.scheme in ("http", "https") else ""
    except ValueError:
        return ""


def _clean_url(url):
    """Without a login part, which can make a link look like it leads to another site."""
    url = str(url or "").strip()
    return re.sub(r"^(https?://)[^/?#]*@", r"\1", url) if _host(url) else ""


def _item(title, url, when, snippet="", source="", site=""):
    """`site` is the publisher's address when `url` is only a redirect to it."""
    title, snippet = (" ".join(html_to_text(text).split()) for text in (title, snippet))
    host = _host(url)
    return {"title": title, "url": _clean_url(url), "when": when, "source": " ".join(html_to_text(source).split()) or host,
            "snippet": make_excerpt(snippet, 600), "host": _host(site) or host}


def _tavily(post, key, query, count):
    response = _call(post, TAVILY, headers={**HEADERS, "Authorization": f"Bearer {key}"},
                     json={"query": query, "topic": "general", "search_depth": "basic", "max_results": count, "time_range": "year", "include_published_date": True})
    return [_item(r.get("title"), r.get("url"), _when(r.get("published_date")), r.get("content")) for r in _rows(response, "results")]


def _google(get, company, track):
    response = _call(get, GOOGLE, headers=HEADERS, params={"q": f'"{company}" {SEARCH[track]} when:365d', "hl": "en-US", "gl": "US", "ceid": "US:en"})
    raw = response.content
    if len(raw) > MAX_XML:
        raise _Failed("answer too large")
    try:
        # Decoding first means a DOCTYPE cannot hide in another encoding.
        text = raw.decode("utf-8")
        if "<!doctype" in text.lower():
            raise _Failed("unsafe XML")
        root = ET.fromstring(text)
    except (ValueError, ET.ParseError):
        raise _Failed("unreadable answer") from None
    items = []
    for node in root.iter("item"):
        source = node.find("source")
        publisher, site = ((source.text or "").strip(), source.get("url")) if source is not None else ("", "")
        title = (node.findtext("title") or "").strip().removesuffix(f" - {publisher}")
        item = _item(title, node.findtext("link"), _when(node.findtext("pubDate")), node.findtext("description"), publisher, site)
        # Google's description is normally the headline and publisher again.
        if _plain(item["snippet"]).startswith(_plain(item["title"])):
            item["snippet"] = ""
        items.append(item)
    return items


def _hacker_news(get, company, now):
    response = _call(get, HN, headers=HEADERS, params={"query": f'"{company}"', "tags": "story", "hitsPerPage": 30,
                                                       "numericFilters": f"created_at_i>{int((now - YEAR).timestamp())}"})
    return [_item(r.get("title"), r.get("url") or f"https://news.ycombinator.com/item?id={r.get('objectID')}", _when(r.get("created_at")), r.get("story_text"))
            for r in _rows(response, "hits")]


def _plain(text):
    return " ".join(re.findall(r"\w+", text.lower()))


def _same(a, b, name):
    """The same page, the same headline, or one event told by two publishers."""
    url = [re.sub(r"^https?://(?:www\.)?|[?&]utm_[^&#]*|#.*$", "", i["url"]).rstrip("/") for i in (a, b)]
    titles = [_plain(i["title"]) for i in (a, b)]
    if url[0] == url[1] or SequenceMatcher(None, *titles, autojunk=False).ratio() >= 0.9:
        return True
    if not (a["when"] and b["when"]):
        return False
    apart = abs(a["when"] - b["when"])
    # One funding round or takeover gets dozens of differently worded headlines.
    if apart <= timedelta(days=30) and DEAL.search(a["title"]) and DEAL.search(b["title"]):
        return True
    words = [{w for w in t.split() if len(w) > 2} - set(_plain(name).split()) for t in titles]
    shared = len(words[0] & words[1])
    return apart <= timedelta(days=14) and shared >= 3 and shared >= 0.4 * min(map(len, words))


def _relevant(items, kind, mentions, now):
    kept = []
    for item in items:
        title, text = item["title"], f"{item['title']}\n{item['snippet']}"
        if not title or not item["url"] or not mentions.search(text) or (item["when"] and item["when"] < now - YEAR):
            continue
        if kind == "interview" and not re.search(r"\binterview", text, re.I):
            continue
        if kind == "news" and (STOCK.search(title) or any(JOB_HOSTS.search(h) for h in (item["host"], _host(item["url"]))) or (JOB_AD.search(title) and not JOB_NEWS.search(title))):
            continue
        kept.append(item)
    return kept


def _own(item, name):
    return _plain(name).replace(" ", "") in item["host"].replace("-", "").split(".")


def _is_post(item, name):
    """The company's own home, index and careers pages match every search but report nothing."""
    path = urlsplit(item["url"]).path.strip("/")
    return not _own(item, name) or len(re.findall(r"[^\W_]+", path.rpartition("/")[2])) >= 3 and not re.search(r"(?:^|/)(?:careers|jobs|join-us|about\S*|tag|category)/", path)


def _pick(items, limit, rank, name):
    chosen = []
    for item in sorted(items, key=rank, reverse=True):
        if len(chosen) < limit and not any(_same(item, other, name) for other in chosen):
            chosen.append(item)
    return chosen


def fetch(company, title, track, key="", now=None, get=requests.get, post=requests.post):
    now = now or datetime.now(timezone.utc)
    track = track if track in SEARCH else "swe"
    full = " ".join(str(company or "").replace('"', " ").split())
    name = " ".join(re.sub(r"\([^)]*\)", " ", full).split()) or full
    if not name:
        return [], "No company name was given, so no news was looked up."
    mentions = re.compile("|".join(rf"(?<!\w){re.escape(n)}(?!\w)" for n in (full, name)), re.I)
    oldest = datetime.min.replace(tzinfo=timezone.utc)

    def attempt(kind, source, *args):
        try:
            return [i for i in _relevant(source(*args), kind, mentions, now) if _is_post(i, name)], ""
        except _Failed as exc:
            return [], str(exc)

    def newest(item):
        return item["when"] or oldest

    def rank(item):
        words = ENGINEERING[track]
        # A retelling often mixes in older figures, so the company's own post wins.
        return (bool(words.search(item["title"])) + bool(words.search(item["snippet"])) + 2 * _own(item, name), bool(mentions.search(item["title"])), newest(item))

    news, interview, extra = [], [], ""
    if key:
        news, problem = attempt("news", _tavily, post, key, f"{name} official blog engineering announcement", 8)
        interview, trouble = attempt("interview", _tavily, post, key, f"{name} {title} interview process questions", 3)
        why = f"Tavily failed ({problem})" if problem else "Tavily found no usable news"
        extra = f"interview search failed: {trouble}" if trouble and not problem else ""
    else:
        why = "TAVILY_API_KEY is not set"
    used = "Tavily"
    distinct = len(_pick(news, MAX_NEWS, rank, name))
    if distinct < ENOUGH:
        google, google_problem = attempt("news", _google, get, name, track)
        hn, hn_problem = attempt("news", _hacker_news, get, name, now)
        used = f"Tavily found only {distinct}, so Google News and Hacker News were added" if news else f"{why}, so Google News and Hacker News were used"
        news = news + google + hn
        extra = "; ".join(filter(None, [extra, google_problem and f"Google News failed: {google_problem}", hn_problem and f"Hacker News failed: {hn_problem}"]))

    news = sorted(_pick(news, MAX_NEWS, rank, name), key=newest, reverse=True)
    interview = _pick(interview, MAX_INTERVIEW, newest, name)
    items = [{"id": f"n{n}", "kind": kind, "title": i["title"], "url": i["url"], "date": i["when"].date().isoformat() if i["when"] else None,
              "source": i["source"], "snippet": i["snippet"]}
             for n, (kind, i) in enumerate([("news", i) for i in news] + [("interview", i) for i in interview], 1)]
    return items, redact(f"{used}: {len(items)} item{'' if len(items) == 1 else 's'}{f' ({extra})' if extra else ''}.")
