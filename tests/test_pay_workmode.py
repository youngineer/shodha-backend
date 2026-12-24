import pytest

from radar import pay, workmode
from radar.classify import parse_relocation


@pytest.mark.parametrize("text, country, low, high, currency, period", [
    ("The salary range is $150K - $210K per year", None, 150000, 210000, "USD", "yearly"),
    ("Base salary: SGD 8,000 - 11,000/mo", None, 8000, 11000, "SGD", "monthly"),
    ("CTC: INR 25L - 40L", None, 2500000, 4000000, "INR", "yearly"),
    ("Compensation: ₹25-40 LPA", None, 2500000, 4000000, "INR", "yearly"),
    ("Pay: $65.00 - $80.50 per hour", None, 65, 80.5, "USD", "hourly"),
    ("Annual Salary:\n$320,000—$405,000 USD", None, 320000, 405000, "USD", "yearly"),
    ("Salary €60.000 - €75.000", None, 60000, 75000, "EUR", "yearly"),
    ("Salary: $120,000 - $140,000", "Australia", 120000, 140000, "AUD", "yearly"),
    ("Salary up to £90,000 per year", None, None, 90000, "GBP", "yearly"),
    ("salary 6,000,000 - 9,000,000 JPY annually", None, 6000000, 9000000, "JPY", "yearly"),
])
def test_reads_stated_pay(text, country, low, high, currency, period):
    got = pay.parse(text, country)
    assert (got["salary_min"], got["salary_max"], got["salary_currency"], got["salary_period"]) == (low, high, currency, period)
    assert got["salary_raw"] and got["salary_usd_annual_est"]


@pytest.mark.parametrize("text", [
    "We raised $150M - $200M from investors", "$5,000 sign-on bonus and base pay", "401k match $10,000 salary", "We manage $50 billion in assets",
    "Competitive salary", "Pay: 4,500 - 6,000", "Salary: competitive, 3-5 years of experience", "", None,
])
def test_never_invents_pay(text):
    assert pay.parse(text) == pay.NONE


def test_structured_pay_drops_placeholders_and_keeps_unknown_currencies():
    assert pay.make(1, 2, "USD", "yearly") == pay.NONE
    assert pay.make(None, None, "USD", "yearly") == pay.NONE
    odd = pay.make(100, 200, "TWD", "monthly")
    assert odd["salary_min"] == 100 and odd["salary_usd_annual_est"] is None
    assert pay.make(207000, 285000, "USD", "yearly", "$207K - $285K")["salary_raw"] == "$207K - $285K"


def test_a_yearly_amount_marked_as_monthly_is_shown_but_not_compared():
    got = pay.make(170000, 300000, "USD", "monthly", "$170K - $300K per month")
    assert got["salary_raw"] == "$170K - $300K per month" and got["salary_usd_annual_est"] is None


def test_pay_claims_are_checked_against_the_text():
    assert pay.stated_in("$150,000 - $210,000", "Pay is $150,000 to $210,000.")
    assert not pay.stated_in("$150,000 - $210,000", "Pay is $150,000.")
    assert not pay.stated_in("competitive", "competitive pay")


@pytest.mark.parametrize("structured, places, title, text, mode, basis, scope", [
    ("Hybrid", ["Remote"], "Engineer", "", "Hybrid", "source", None),
    ("OnSite", ["Tokyo"], "Engineer", "", "On-site", "source", None),
    (None, ["Remote - US"], "Engineer", "", "Remote", "title", "Country-Restricted"),
    (None, ["Remote, APAC"], "Engineer", "", "Remote", "title", "APAC"),
    (None, ["Remote (Worldwide)"], "Engineer", "", "Remote", "title", "Global"),
    (None, ["Remote"], "Engineer", "", "Remote", "title", None),
    (None, ["Singapore"], "FPGA Engineer (Hybrid)", "", "Hybrid", "title", None),
    (None, ["Singapore"], "Remote Sensing Engineer", "", "Unspecified", None, None),
    (None, ["Singapore"], "Hybrid Bonding Engineer", "", "Unspecified", None, None),
    (None, ["Singapore"], "Engineer", "You will work 3 days a week in our office.", "Hybrid", "description", None),
    (None, ["Singapore"], "Engineer", "We build remote monitoring tools.", "Unspecified", None, None),
])
def test_work_mode(structured, places, title, text, mode, basis, scope):
    assert workmode.detect(structured, places, title, text) == {"work_mode": mode, "work_mode_basis": basis, "remote_scope": scope}


def test_relocation():
    assert parse_relocation("Relocation assistance is available for this role.")[0] == "Yes"
    assert parse_relocation("We are unable to offer relocation assistance.")[0] == "No"
    assert parse_relocation("Relocation support is not provided.")[0] == "No"
    assert parse_relocation("You will write RTL.") == ("Not stated", None)


def test_a_monthly_allowance_is_not_a_salary():
    assert pay.parse("Perks and pay: $500 per month for wellness", "United States") == pay.NONE
    assert pay.parse("Pay: INR 40,000 per month", "India")["salary_usd_annual_est"]
