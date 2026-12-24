"""What a job's pay is worth where it is, and which work visa it could lead to.

Living costs, taxes and visa rules come from config/living.json and config/visas.json, each figure with its official source.
Pay is never estimated: without a comparable stated pay there is no take-home pay, no points and no tier. The ranking does not use any of this.
"""
from functools import lru_cache

from .pay import PER_YEAR, _rates
from .util import load_config

TABLE_KEYS = ("living_usd", "living_place", "take_home_usd", "value_points", "value_tier", "visa_path", "visa_route")
DETAIL_KEYS = ("visa_note", "visa_source")
NONE = dict.fromkeys(TABLE_KEYS + DETAIL_KEYS)
HOME = "India"  # the owner needs no visa here
CITY_STATES = {"Singapore", "Hong Kong", "Macau"}  # "Singapore average" would sound odd
EURO = ("Ireland", "Germany", "Netherlands", "France", "Belgium", "Austria", "Spain", "Portugal", "Italy", "Greece", "Finland", "Estonia", "Lithuania", "Cyprus", "Luxembourg", "Malta", "Bulgaria")
CURRENCY = dict.fromkeys(EURO, "EUR") | {
    "Singapore": "SGD", "Australia": "AUD", "Japan": "JPY", "Malaysia": "MYR", "Taiwan": "TWD", "Hong Kong": "HKD", "South Korea": "KRW", "New Zealand": "NZD",
    "China": "CNY", "Macau": "MOP", "Vietnam": "VND", "Thailand": "THB", "Philippines": "PHP", "Indonesia": "IDR", "Sri Lanka": "LKR", "Bangladesh": "BDT", "Cambodia": "KHR",
    "India": "INR", "United States": "USD", "Canada": "CAD", "United Kingdom": "GBP", "Switzerland": "CHF", "Poland": "PLN", "Czechia": "CZK", "Hungary": "HUF",
    "Romania": "RON", "Serbia": "RSD", "Sweden": "SEK", "Norway": "NOK", "Denmark": "DKK", "Ukraine": "UAH", "Israel": "ILS", "United Arab Emirates": "AED",
    "Saudi Arabia": "SAR", "Qatar": "QAR", "Bahrain": "BHD", "Türkiye": "TRY", "Egypt": "EGP", "Morocco": "MAD", "South Africa": "ZAR", "Brazil": "BRL",
    "Mexico": "MXN", "Argentina": "ARS", "Colombia": "COP", "Chile": "CLP", "Costa Rica": "CRC", "Pakistan": "PKR"}
_WITH_THE = {"United Kingdom", "Netherlands", "United Arab Emirates", "Philippines", "United States"}
_SIGN = {"SGD": "S$", "AUD": "A$", "EUR": "€", "GBP": "£", "MYR": "RM", "USD": "US$"}
_PER = {"yearly": "a year", "monthly": "a month"}


@lru_cache(maxsize=1)
def _living():
    data = load_config("living.json")
    return data, {(area["country"], city): area for area in data["areas"] for city in area["cities"]}


@lru_cache(maxsize=1)
def _visas():
    return load_config("visas.json")["countries"]


def city_factor(area):
    """How dear the area is against its country, 1 being average, with each part weighted by what one-person households spend on it."""
    data, index = _living()[0], area["index"]
    if not isinstance(index, dict):
        return index / 100  # the source has one figure for everything
    basket, average = data["us_single_person"]["basket"], data["us_average_index"] if area["country"] == "United States" else {}
    total = sum(basket.values())
    spent = {part: basket["rent"] + basket["utilities"] if part == "housing" else basket.get(part) for part in index}
    if "rest" in index:
        spent["rest"] = total - sum(usd for usd in spent.values() if usd)
    return sum(spent[part] * index[part] / average.get(part, 100) for part in index) / total


def living_cost(country, city=None):
    """(US dollars a year for one person, the place that figure is for), from the city if we have it, else from the country."""
    data, areas = _living()
    if country not in data["countries"]:
        return None, None
    area = areas.get((country, city))
    usd = data["us_single_person"]["usd"] * data["countries"][country]["price_level"] * (city_factor(area) if area else 1)
    return int(round(usd, -2)), area["place"] if area else country if country in CITY_STATES else f"{country} average"


def points(living, take_home):
    """How many of every 100 earned after tax are left after living costs, never below 0."""
    return max(0, min(100, round(100 * (1 - living / take_home))))


def tier(value):
    return [name for name, start in _living()[0]["tiers"].items() if value >= start][-1]


def pay_is_elsewhere(job):
    """True when the pay is in the money of another country the posting lists, so it is most likely the pay for that country."""
    currency, country = job.get("salary_currency"), job.get("country")
    return bool(currency) and currency != CURRENCY.get(country) and currency in {CURRENCY.get(c) for c in job.get("countries") or [] if c != country}


def _money(amount, currency, period):
    sign = _SIGN.get(currency, f"{currency} ")
    return f"{sign}{amount:,.0f} {_PER[period]}"


def _stated(job, rule):
    """The stated pay as (low end, middle, is it a range) in the rule's currency and period, or None when the two can't be compared."""
    values = [v for v in (job.get("salary_min"), job.get("salary_max")) if v is not None]
    currency, period, rates = job.get("salary_currency"), job.get("salary_period"), _rates()
    # Pay in a known currency but without a yearly figure has an unclear period, see pay.make
    if not values or period not in PER_YEAR or currency in rates and not job.get("salary_usd_annual_est"):
        return None
    if currency == rule["currency"]:
        rate = 1  # no exchange rate needed, so the comparison is exact
    elif currency in rates and rule["currency"] in rates:
        rate = rates[rule["currency"]] / rates[currency]
    else:
        return None
    factor = rate * PER_YEAR[period] / PER_YEAR[rule["period"]]
    return min(values) * factor, sum(values) / len(values) * factor, len(set(values)) > 1


def _visa(job, elsewhere):
    says, country = job.get("visa"), job.get("country")
    if country == HOME:  # also when the posting says no sponsorship: nobody from here needs it
        return {"visa_path": "home"}
    rule = _visas().get(country)
    if says == "No":
        return {"visa_path": "no"}
    found = {"visa_path": "confirmed"} if says == "Yes" else {}
    if not rule:
        return found
    owner = f"{'The ' if country in _WITH_THE else ''}{country}'{'' if country.endswith('s') else 's'}"
    if rule["kind"] != "minimum":
        if says == "Yes":  # a sponsor still has to win the US lottery
            return {**found, "visa_note": f"The posting offers sponsorship, but US work visas are drawn by lottery each year. {rule['note']}", "visa_source": rule["source"]} if rule["kind"] == "lottery" else found
        basis = "US work visas are drawn by lottery each year." if rule["kind"] == "lottery" else f"{owner} {rule['route']} has no fixed lowest pay."
        return {"visa_path": "possible", "visa_route": rule["route"], "visa_note": f"Estimate. {basis} {rule['note']}", "visa_source": rule["source"]}

    # The middle of the range is compared, as for the points: an offer can land anywhere in it. When only the low end falls short, the note says so.
    needs = f"{owner} {rule['route']} needs at least {_money(rule['amount'], rule['currency'], rule['period'])}{' ' + rule['since'] if rule.get('since') else ''}."
    pay = None if elsewhere else _stated(job, rule)
    if pay:
        low, middle, is_range = pay
        about = "" if job["salary_currency"] == rule["currency"] else "about "
        states = f"{'The middle of the stated range' if is_range else 'The stated pay'} is {about}{_money(middle, rule['currency'], rule['period'])}"
        enough = middle >= rule["amount"]
    if says == "Yes":  # the posting's word stands, but a pay under the minimum is worth asking about
        return found if not pay or enough else {**found, "visa_note": f"The posting offers sponsorship, but its pay looks too low. {needs} {states}.", "visa_source": rule["source"]}
    if pay:
        path, text = "likely" if enough else "below", f"Estimate. {needs} {states}{', but its low end is under the minimum' if enough and low < rule['amount'] else ''}."
    elif elsewhere:
        path, text = None, f"{needs} The posting lists several countries and its pay is in the currency of another one, so this can't be checked."
    elif job.get("salary_raw"):
        path, text = None, f"{needs} The stated pay can't be compared with it."
    else:
        path, text = None, f"{needs} The posting does not state its pay, so this can't be checked."
    return {"visa_path": path, "visa_route": rule["route"], "visa_note": f"{text} {rule['note']}", "visa_source": rule["source"]}


def add(job):
    """Set all keys on the job, None where something is not known."""
    country, elsewhere = job.get("country"), pay_is_elsewhere(job)
    living, place = living_cost(country, job.get("city"))
    job.update(NONE, living_usd=living, living_place=place, **_visa(job, elsewhere))
    share = _living()[0]["countries"].get(country, {}).get("take_home")
    if job.get("salary_usd_annual_est") and share and not elsewhere:
        job["take_home_usd"] = int(round(job["salary_usd_annual_est"] * share["share"], -2))
        job["value_points"] = points(living, job["take_home_usd"])
        job["value_tier"] = tier(job["value_points"])
    return job


def about():
    """What the page needs to know about these figures: exchange rates, how they were worked out and when they were checked."""
    data, rates = _living()[0], load_config("fx.json")
    sources = [{"name": data["sources"][key]["name"], "url": data["sources"][key]["url"]} for key in data["method_sources"]]
    return {"rates": rates["per_usd"], "rates_date": rates["date"], "visas": {"checked": load_config("visas.json")["date"]},
            "living": {"date": data["date"], "tiers": data["tiers"], "method": data["method"], "sources": sources}}
