"""Pay: read it from feed fields or from the posting's own words. Nothing is ever estimated from the title, level or city.

Every result has the same keys. `salary_raw` is what the source said, the numbers are what we read in it, and
`salary_usd_annual_est` is only a rough common scale for sorting and comparing.
"""
import re
from functools import lru_cache

from .util import load_config

KEYS = ("salary_raw", "salary_min", "salary_max", "salary_currency", "salary_period", "salary_usd_annual_est")
NONE = dict.fromkeys(KEYS)
PER_YEAR = {"yearly": 1, "monthly": 12, "hourly": 2080}
# A dollar sign means the local dollar in these countries, and US dollars anywhere else.
LOCAL_DOLLAR = {"Singapore": "SGD", "Australia": "AUD", "New Zealand": "NZD", "Hong Kong": "HKD", "Canada": "CAD"}


@lru_cache(maxsize=1)
def _rates():
    return load_config("fx.json")["per_usd"]


def usd_per_year(low, high, currency, period):
    """Middle of the range in US dollars a year, or None when a part is missing."""
    values = [v for v in (low, high) if v is not None]
    if not values or currency not in _rates() or period not in PER_YEAR:
        return None
    return round(sum(values) / len(values) * PER_YEAR[period] / _rates()[currency])


def _plain(value):
    return None if value is None else int(value) if float(value).is_integer() else round(float(value), 2)


def make(low, high, currency, period, raw=None):
    """A pay record from known parts, or NONE when they make no sense."""
    low, high = (float(v) if v else None for v in (low, high))
    if low is None and high is None or low and high and low > high:
        return dict(NONE)
    currency = (currency or "").upper() or None
    if currency and not re.fullmatch(r"[A-Z]{3}", currency):
        currency = None
    estimate = usd_per_year(low, high, currency, period)
    if estimate is not None and not 1_500 <= estimate <= 3_000_000:
        return dict(NONE)  # placeholders such as "$1 to $2"
    if estimate is not None and period != "yearly" and estimate > 1_000_000:
        estimate = None  # most likely a yearly amount with the wrong period. Shown as stated, but not compared
    if not raw:
        amounts = " - ".join(f"{_plain(v):,}" for v in dict.fromkeys((low, high)) if v is not None)
        words = "" if low is not None and high is not None else "from " if high is None else "up to "
        raw = " ".join(p for p in (currency, words + amounts, {"yearly": "per year", "monthly": "per month", "hourly": "per hour"}.get(period)) if p)
    return {"salary_raw": re.sub(r"\s+", " ", raw).strip()[:120], "salary_min": _plain(low), "salary_max": _plain(high),
            "salary_currency": currency, "salary_period": period, "salary_usd_annual_est": estimate}


def period_of(text):
    """yearly, monthly or hourly from words such as "1 YEAR", "per-hour-wage" or "p.a."."""
    text = (text or "").lower()
    for period, pattern in (("hourly", r"hour|\bhr\b|/ ?h\b"), ("monthly", r"month|/ ?mo\b|\bp\.?m\b|\bpcm\b"),
                            ("yearly", r"year|annual|annum|/ ?yr\b|\byr\b|\bp\.?a\b|\bctc\b|\blpa\b")):
        if re.search(pattern, text):
            return period
    return None


# ---------------------------------------------------------------- pay written in the text

_CODES = "USD|SGD|AUD|NZD|HKD|CAD|INR|EUR|GBP|JPY|CNY|RMB|KRW|MYR|THB|PHP|IDR|CHF|SEK|NOK|DKK|PLN|CZK|ILS|BRL|MXN|AED|SAR|ZAR|HUF|RON|TRY"
_SYMBOLS = {"us$": "USD", "s$": "SGD", "sg$": "SGD", "a$": "AUD", "au$": "AUD", "nz$": "NZD", "hk$": "HKD", "c$": "CAD", "ca$": "CAD", "€": "EUR", "£": "GBP",
            "¥": "JPY", "₹": "INR", "rs": "INR", "rs.": "INR", "₩": "KRW", "rm": "MYR", "rmb": "CNY"}
_CUR = rf"(?:(?:US|SG|AU|NZ|HK|CA|S|A|C)?\$|€|£|¥|₹|₩|\bRs\.?|\bRM(?=\s?\d)|\b(?:{_CODES})\b)"
_NUM = r"\d{1,3}(?:[,\u202f\u00a0 ]\d{2,3})+(?:\.\d{1,2})?|\d{1,3}(?:\.\d{3})+(?!\d)|\d+(?:\.\d+)?"
_UNIT = r"(?:\s?(?:k|K|L|l|LPA|lpa|lakhs?|Lakhs?|lacs?)\b)"
_MONEY = re.compile(
    rf"(?P<c1>{_CUR})?\s?(?P<n1>{_NUM})(?P<u1>{_UNIT})?\s?(?P<c2>{_CUR})?(?:\s?(?:/|per|a)\s?(?:year|yr|month|mo|hour|hr|annum))?"
    rf"(?:\s?(?:-|–|—|~|to|and)\s?(?P<c3>{_CUR})?\s?(?P<n2>{_NUM})(?P<u2>{_UNIT})?\s?(?P<c4>{_CUR})?)?")
_ABOUT_PAY = re.compile(
    r"\b(?:salar(?:y|ies)|compensation|pay|paid|remuneration|wages?|base|ote|on[- ]target|ctc|annual(?:ly)?|per (?:year|annum|month|hour)|hourly|monthly)\b|/ ?(?:yr|hr|mo|year|hour|month)\b", re.I)
_NOT_PAY = re.compile(
    r"\b(?:raised|funding|valuation|valued|revenue|series [a-h]\b|billions?|millions?|bn|arr|aum|assets|invest(?:ed|ment|ors?)|sign[- ]?on|signing|referral|"
    r"reimburse\w*|allowance|budgets?|customers|401|insurance|stipends?|perks?|credits?|donat\w+|matching|contribution|transactions?|savings|equipment|prize|fees?|tuition)\b|\$\s?\d[\d.,]*\s?(?:m|b|mm|bn)\b", re.I)


_STRONG = {"USD", "EUR", "GBP", "CHF", "CAD", "AUD", "NZD", "SGD"}


def _currency(token, country):
    token = (token or "").strip()
    if not token:
        return None
    if token == "$":
        return LOCAL_DOLLAR.get(country, "USD")
    return _SYMBOLS.get(token.lower()) or {"RMB": "CNY"}.get(token.upper(), token.upper())


def _number(text, unit):
    text = text.replace("\u202f", "").replace("\u00a0", "").replace(" ", "").replace(",", "")
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+", text):
        text = text.replace(".", "")  # 60.000 in much of Europe
    value = float(text)
    unit = (unit or "").strip().lower()
    return value * (1000 if unit == "k" else 100_000 if unit else 1)


def _read(match, around, country, need_range):
    """The pay in one regex match, or None when it does not hold together."""
    codes = [match["c2"], match["c4"], match["c1"], match["c3"]]
    named = [c for c in codes if c and c.strip() != "$"]
    currency = _currency(named[0] if named else next((c for c in codes if c), None), country)
    if not currency:
        return None
    unit1, unit2 = match["u1"], match["u2"]
    low = _number(match["n1"], unit1 or (unit2 if match["n2"] else None))
    high = _number(match["n2"], unit2 or (unit1 if float(re.sub(r"[^\d.]", "", match["n2"]) or 0) < 1000 else None)) if match["n2"] else None
    period = "yearly" if re.search(r"lpa|lakh|lac|\bl\b", f"{unit1 or ''} {unit2 or ''}", re.I) else period_of(around)
    if high is None:
        if need_range or not period:
            return None
        before = around[: around.find(match.group(0).strip())].lower()[-25:]
        low, high = (None, low) if re.search(r"\bup to\s*$|\bmaximum(?: of)?\s*$", before) else (low, None) if re.search(r"\b(?:from|starting (?:at|from)|minimum(?: of)?|at least)\s*$", before) else (low, low)
    elif low > high or high > low * 6:
        return None
    if period is None and (usd_per_year(low, high, currency, "yearly") or 0) >= 25_000:
        period = "yearly"  # nobody earns this much a month or an hour in these jobs
    estimate = usd_per_year(low, high, currency, period)
    if estimate is not None and not 3_000 <= estimate <= 1_500_000:
        return None
    if estimate is None and period is None and (high or low) < 500:
        return None
    if period == "monthly" and currency in _STRONG and (high or low) < 1000:
        return None  # "$500 a month" is an allowance for meals or sport, not a salary
    words = "up to " if low is None else "from " if high is None else ""
    return make(low, high, currency, period, words + match.group(0).strip(" ,;.-"))


def parse(text, country=None):
    """The first pay range the text states, or NONE."""
    lines = [line.strip() for line in (text or "").split("\n") if line.strip()]
    for need_range in (True, False):  # a range says more than a single figure
        for i, line in enumerate(lines):
            if not re.search(r"\d", line) or not re.search(_CUR, line, re.I):
                continue
            for match in _MONEY.finditer(line):
                if not any(match[c] for c in ("c1", "c2", "c3", "c4")):
                    continue
                near = line[max(0, match.start() - 140): match.end() + 60]
                heading = lines[i - 1] if i and len(lines[i - 1]) < 200 else ""
                context = near if len(line) > 60 else f"{heading} {near}"
                if not _ABOUT_PAY.search(context) or _NOT_PAY.search(line[max(0, match.start() - 60): match.end() + 25]):
                    continue
                after = line[match.end(): match.end() + 40]
                found = _read(match, f"{context[:200] if period_of(after) is None and period_of(match.group(0)) is None else line[max(0, match.start() - 25): match.end()] + after}", country, need_range)
                if found:
                    return found
    return dict(NONE)


def stated_in(raw, text):
    """Whether every figure in a claimed pay string really stands in the text. Guards against invented pay."""
    def figures(value):
        return {re.sub(r"[^\d]", "", n) for n in re.findall(r"\d[\d,.\u202f\u00a0 ]*", value or "")} - {""}

    claimed = figures(raw)
    return bool(claimed) and claimed <= figures(text)
