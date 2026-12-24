import pytest

from radar.geo import locate


@pytest.mark.parametrize("text,region,country", [
    ("Indianapolis, Indiana", "Other", "United States"),
    ("Indianapolis, IN", "Other", "United States"),
    ("Remote - Indiana, USA", "Other", "United States"),
    ("Bangalore, IN", "India", "India"),
    ("Bengaluru, India", "India", "India"),
    ("IND - Karnataka - Bengaluru - Central", "India", "India"),
    ("Malaysia, Penang", "APAC", "Malaysia"),
    ("Singapore", "APAC", "Singapore"),
    ("TWN - T'ai-wan - Hsinchu", "APAC", "Taiwan"),
    ("Hong Kong - China", "APAC", None),
    ("Melbourne, FL", "Other", "United States"),
    ("Melbourne, Victoria, Australia", "APAC", "Australia"),
    ("Perth, WA", "APAC", "Australia"),
    ("Vancouver, WA", "Other", "United States"),
    ("Cambridge, MA", "Other", "United States"),
    ("Cambridge, United Kingdom", "Other", "United Kingdom"),
    ("US, CA, Santa Clara", "Other", "United States"),
    ("Toronto, Ontario, Canada", "Other", "Canada"),
    ("London, Ontario, Canada", "Other", "Canada"),
    ("Santa Clara,CA", "Other", "United States"),
    ("Westborough-MA", "Other", "United States"),
    ("Munich, DE", "Other", "Germany"),
    ("Wilmington, DE", "Other", "United States"),
    ("Albuquerque, New Mexico", "Other", "United States"),
    ("Shanghai,CHN", "APAC", "China"),
    ("Tokyo JP", "APAC", "Japan"),
    ("東京都中央区", "APAC", "Japan"),
    ("Remote - APAC", "APAC", None),
    ("Remote", "Other", None),
])
def test_single_location(text, region, country):
    got = locate([text])
    assert got["region"] == region
    if country:
        assert got["country"] == country


def test_best_ranked_region_wins_across_cities():
    assert locate(["Bangalore, India", "Austin, TX", "Penang, Malaysia"])["country"] == "Malaysia"
    assert locate(["Bangalore, India; Austin, TX"])["region"] == "Other"
    assert locate(["London; Singapore; New York"])["country"] == "Singapore"


def test_comma_separated_list_of_cities():
    got = locate(["Hong Kong, Sydney"])
    assert got["region"] == "APAC"
    assert set(got["countries"]) == {"Hong Kong", "Australia"}


def test_structured_country_code_fills_gaps():
    assert locate(["Remote"], ["SG"])["country"] == "Singapore"


def test_new_south_wales_is_not_wales():
    assert locate(["Sydney, New South Wales, Australia; Sydney"])["countries"] == ["Australia"]
    assert locate(["Cardiff, Wales"])["countries"] == ["United Kingdom"]
    assert set(locate(["Sydney, New South Wales, Australia; London, UK"])["countries"]) == {"Australia", "United Kingdom"}
