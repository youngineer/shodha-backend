import re

import pytest

from radar import geo, pay, trends, worth
from radar.util import load_config

LIVING, VISAS = load_config("living.json"), load_config("visas.json")
NAMES = {place[0] for place in geo.PLACES.values()}


def job(country="Singapore", city=None, visa="Not stated", countries=None, **stated):
    found = pay.make(stated.get("low"), stated.get("high"), stated.get("currency"), stated.get("period", "yearly")) if stated else pay.NONE
    return worth.add({"country": country, "city": city, "countries": countries or [country], "visa": visa, **found})


@pytest.mark.parametrize("living, take_home, points, tier", [
    (100, 100, 0, "Low"), (150, 100, 0, "Low"), (76, 100, 24, "Low"), (75, 100, 25, "Medium"), (56, 100, 44, "Medium"), (55, 100, 45, "High"),
    (36, 100, 64, "High"), (35, 100, 65, "Best"), (0, 100, 100, "Best"),
])
def test_points_and_tiers(living, take_home, points, tier):
    assert worth.points(living, take_home) == points
    assert worth.tier(points) == tier


def test_no_pay_means_no_points_but_still_a_living_cost():
    got = job("Germany", "Munich")
    assert got["living_usd"] > 0 and got["living_place"] == "Munich"
    assert (got["take_home_usd"], got["value_points"], got["value_tier"]) == (None, None, None)


@pytest.mark.parametrize("country, visa, path", [(None, "Not stated", None), (None, "Yes", "confirmed"), (None, "No", "no"), ("Atlantis", "Not stated", None)])
def test_unknown_country_only_keeps_what_the_posting_says(country, visa, path):
    got = job(country, visa=visa, low=100000, high=120000, currency="USD")
    assert got["visa_path"] == path
    assert all(got[key] is None for key in worth.NONE if key != "visa_path")


def test_every_key_is_always_set():
    assert set(worth.NONE) <= set(worth.add({}))


def test_country_without_a_tax_figure_gets_a_living_cost_and_no_points():
    got = job("Brazil", low=100000, high=120000, currency="USD")
    assert got["living_usd"] and got["value_points"] is None and got["take_home_usd"] is None


def test_city_beats_country_and_unknown_city_falls_back():
    average, munich, village = job("Germany"), job("Germany", "Munich"), job("Germany", "Duisburg")
    assert munich["living_usd"] > average["living_usd"] == village["living_usd"]
    assert village["living_place"] == "Germany average" and job("Singapore")["living_place"] == "Singapore"
    assert job("United States", "San Francisco")["living_place"] == "San Francisco area"
    assert job("United Kingdom", "Munich")["living_place"] == "United Kingdom average"  # a city only counts in its own country


def test_city_factor_weighs_rent_as_one_person_households_do():
    basket, average = LIVING["us_single_person"]["basket"], LIVING["us_average_index"]
    total = LIVING["us_single_person"]["usd"]
    assert sum(basket.values()) == total
    assert worth.city_factor({"country": "United States", "index": average}) == pytest.approx(1)
    dear_rent = {**average, "rent": 2 * average["rent"]}
    assert worth.city_factor({"country": "United States", "index": dear_rent}) == pytest.approx(1 + basket["rent"] / total)
    assert worth.city_factor({"country": "Japan", "index": {"rent": 200, "rest": 100}}) == pytest.approx(1 + basket["rent"] / total)
    assert worth.city_factor({"country": "Germany", "index": {"housing": 200, "rest": 100}}) == pytest.approx(1 + (basket["rent"] + basket["utilities"]) / total)
    assert worth.city_factor({"country": "United Kingdom", "index": 120}) == 1.2


def test_figures_add_up():
    got = job("United States", "San Francisco", low=180000, high=220000, currency="USD")
    share = LIVING["countries"]["United States"]["take_home"]["share"]
    assert got["take_home_usd"] == round(200000 * share, -2)
    assert got["value_points"] == round(100 * (1 - got["living_usd"] / got["take_home_usd"]))


def test_pay_under_the_living_costs_gets_zero_points():
    got = job("United States", low=30000, high=30000, currency="USD")
    assert (got["value_points"], got["value_tier"]) == (0, "Low")


@pytest.mark.parametrize("stated, path", [
    (dict(low=6000, high=6000, currency="SGD", period="monthly"), "likely"),  # exactly the minimum
    (dict(low=5990, high=5990, currency="SGD", period="monthly"), "below"),
    (dict(low=5000, high=8000, currency="SGD", period="monthly"), "likely"),  # the middle counts
    (dict(low=72000, high=72000, currency="SGD"), "likely"), (dict(low=71000, high=71000, currency="SGD"), "below"),
    (dict(low=35, high=35, currency="SGD", period="hourly"), "likely"), (dict(low=30, high=30, currency="SGD", period="hourly"), "below"),
    (dict(low=90000, high=110000, currency="USD"), "likely"), (dict(low=30000, high=30000, currency="USD"), "below"),
])
def test_pay_against_a_monthly_minimum(stated, path):
    assert job("Singapore", **stated)["visa_path"] == path


@pytest.mark.parametrize("low, period, path", [(7000, "monthly", "likely"), (6000, "monthly", "below"), (50, "hourly", "likely"), (30, "hourly", "below")])
def test_monthly_and_hourly_pay_against_a_yearly_minimum(low, period, path):
    assert job("Australia", low=low, high=low, currency="AUD", period=period)["visa_path"] == path


def test_note_says_when_only_the_low_end_is_too_low():
    got = job("Singapore", low=5000, high=8000, currency="SGD", period="monthly")
    assert "S$6,500 a month, but its low end is under the minimum" in got["visa_note"]
    assert "low end" not in job("Singapore", low=7000, high=8000, currency="SGD", period="monthly")["visa_note"]


def test_no_stated_pay_leaves_the_path_open_and_says_why():
    got = job("Singapore")
    assert got["visa_path"] is None and got["visa_route"] == "Employment Pass" and "does not state its pay" in got["visa_note"] and got["visa_source"]


def test_routes_without_a_fixed_minimum_are_possible():
    japan, us = job("Japan"), job("United States", low=60000, high=60000, currency="USD")
    assert (japan["visa_path"], us["visa_path"], us["visa_route"]) == ("possible", "possible", "H-1B lottery")
    sponsored = job("United States", visa="Yes")
    assert sponsored["visa_path"] == "confirmed" and "$100,000" in sponsored["visa_note"] and "Estimate" not in sponsored["visa_note"]
    assert "lottery" in us["visa_note"] and japan["visa_note"].startswith("Estimate.")


def test_currency_without_a_rate_is_compared_only_with_itself():
    assert job("Taiwan", low=60000, high=60000, currency="TWD", period="monthly")["visa_path"] == "likely"
    got = job("Taiwan", low=60000, high=60000, currency="USD")
    assert got["visa_path"] is None and "can't be compared" in got["visa_note"]


@pytest.mark.parametrize("says, path", [("Yes", "confirmed"), ("No", "no")])
def test_posting_beats_the_estimate(says, path):
    got = job("Singapore", visa=says, low=9000, high=9000, currency="SGD", period="monthly")
    assert (got["visa_path"], got["visa_route"], got["visa_note"]) == (path, None, None)
    assert job("United States", visa=says)["visa_path"] == path


def test_confirmed_with_too_little_pay_says_so():
    got = job("Singapore", visa="Yes", low=4000, high=4000, currency="SGD", period="monthly")
    assert got["visa_path"] == "confirmed" and "looks too low" in got["visa_note"] and got["visa_source"]


@pytest.mark.parametrize("says", ["Yes", "No", "Not stated"])
def test_home_needs_no_visa_whatever_the_posting_says(says):
    assert job("India", visa=says)["visa_path"] == "home"


@pytest.mark.parametrize("country", ["France", "Canada"])
def test_pay_meant_for_another_listed_country_is_not_used(country):
    got = job(country, countries=[country, "United States"], low=225000, high=300000, currency="USD")
    assert got["living_usd"] and (got["take_home_usd"], got["value_points"], got["value_tier"]) == (None, None, None)
    assert got["visa_path"] in (None, "possible")
    assert country != "France" or "currency of another one" in got["visa_note"]


def test_foreign_pay_still_counts_when_no_listed_country_uses_it():
    assert job("Singapore", low=100000, high=140000, currency="USD")["value_tier"]
    assert job("Singapore", countries=["Singapore", "Japan"], low=100000, high=140000, currency="USD")["value_tier"]
    assert job("Germany", countries=["Germany", "France"], low=60000, high=70000, currency="EUR")["value_tier"]


def test_closed_jobs_carry_what_the_trends_page_needs():
    assert {"company", "country", "living_usd", "value_points", "value_tier"} <= set(trends.CLOSED_FIELDS)


# ---------------------------------------------------------------- the config files

def test_living_config_is_complete():
    sources = LIVING["sources"]
    assert all(s["name"] and s["url"].startswith("https://") and re.fullmatch(r"\d{4}-\d\d-\d\d", s["date"]) for s in sources.values())
    assert set(LIVING["countries"]) <= NAMES
    for entry in LIVING["countries"].values():
        assert entry["source"] in sources and 2022 <= entry["year"] <= 2026 and 0.1 < entry["price_level"] < 1.6
        if take := entry.get("take_home"):
            assert 0.5 < take["share"] <= 1 and take["pay_level"] and take["year"] and take["source"] and set(take["source"]) <= set(sources)
    assert LIVING["us_single_person"]["source"] in sources and set(LIVING["method_sources"]) <= set(sources)
    starts = list(LIVING["tiers"].values())
    assert list(LIVING["tiers"]) == ["Low", "Medium", "High", "Best"] and starts[0] == 0 and starts == sorted(set(starts))


def test_areas_use_the_city_names_of_geo():
    codes = {place[0]: place[2] for place in geo.PLACES.values()}
    seen = set()
    for area in LIVING["areas"]:
        parts = area["index"] if isinstance(area["index"], dict) else {"all": area["index"]}
        assert set(parts) in ({"all"}, {"rent", "utilities", "goods", "services"}, {"housing", "rest"}, {"rent", "rest"})
        assert all(65 < value < 230 for value in parts.values()) and 0.8 < worth.city_factor(area) < 1.6
        assert set(area["source"]) <= set(LIVING["sources"])
        labels = {geo.CITY_LABEL.get(c, c.title()) for c in codes[area["country"]]}
        assert set(area["cities"]) <= labels
        assert not seen & {(area["country"], c) for c in area["cities"]}
        seen |= {(area["country"], c) for c in area["cities"]}


def test_visa_config_is_complete():
    rates = load_config("fx.json")["per_usd"]
    assert set(VISAS["countries"]) <= NAMES
    for country, rule in VISAS["countries"].items():
        assert rule["route"] and rule["note"] and rule["source"].startswith("https://") and re.fullmatch(r"\d{4}-\d\d-\d\d", rule["date"])
        assert rule["kind"] in ("minimum", "none", "lottery")
        if rule["kind"] == "minimum":
            assert rule["currency"] == worth.CURRENCY[country] and rule["period"] in ("yearly", "monthly")
            if rule["currency"] in rates:
                assert 10000 < rule["amount"] * pay.PER_YEAR[rule["period"]] / rates[rule["currency"]] < 80000


def test_every_country_has_a_currency():
    assert set(worth.CURRENCY) == NAMES


def test_text_people_read_has_no_em_dash():
    def strings(value):
        return [value] if isinstance(value, str) else [s for v in (value.values() if isinstance(value, dict) else value if isinstance(value, list) else []) for s in strings(v)]

    made = [job(c, visa=v, low=50000, high=90000, currency="USD")[k] or "" for c in VISAS["countries"] for v in ("Yes", "Not stated") for k in ("visa_note", "living_place")]
    assert not [s for s in strings(LIVING) + strings(VISAS) + made if "\u2014" in s or "\u2013" in s]
