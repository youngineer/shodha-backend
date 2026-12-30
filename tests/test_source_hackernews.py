import pytest

from radar.http import FetchError
from radar.sources import hackernews

API, TEXTS = hackernews.API, hackernews.TEXTS
ENTHOUGHT = ('Enthought | Tokyo, Japan | Senior Infrastructure Engineer | Salary: ¥10M to ¥14M per year | Full-time | HYBRID | '
             '<a href="https:&#x2F;&#x2F;careers.enthought.com&#x2F;jobs&#x2F;senior-infrastructure-engineer-2" rel="nofollow">https:&#x2F;&#x2F;careers.enthought.com&#x2F;jobs&#x2F;senior-infrastructure-eng...</a>'
             '<p>We build scientific software.')
QUALCOMM = "Qualcomm | Canada | Full Time | Engineer | Remote(Canada)| QEMU<p>Work on QEMU."
MESMER = 'Mesmer (YC P25) | Founding Engineer | Berlin | ONSITE | VISA + relocation | €100–140k + 0.5–1% equity<p>See <a href="https:&#x2F;&#x2F;mesmer.example" rel="nofollow">https:&#x2F;&#x2F;mesmer.example</a>'


class FakeHttp:
    def __init__(self, pages):
        self.pages, self.asked = pages, []

    def get(self, url, **kwargs):
        self.asked.append(url)
        page = self.pages.get(url)
        if isinstance(page, Exception):
            raise page
        return page


def pages(kids, children, **items):
    return {
        f"{API}/user/whoishiring.json": {"id": "whoishiring", "submitted": [11, 10]},
        f"{API}/item/11.json": {"id": 11, "title": "Ask HN: Who wants to be hired? (December 2026)", "kids": [1]},
        f"{API}/item/10.json": {"id": 10, "title": "Ask HN: Who is hiring? (December 2026)", "kids": kids},
        f"{TEXTS}/10": {"id": 10, "children": [{"id": i, "created_at": "2026-12-01T16:02:00.000Z", "text": t} for i, t in children]},
        **{f"{API}/item/{k[1:]}.json": v for k, v in items.items()},
    }


def test_reads_a_posting():
    listing = hackernews.fetch({}, FakeHttp(pages([101, 102], [(101, ENTHOUGHT), (102, QUALCOMM)])))
    first, second = listing[0]
    assert listing[1] is True
    assert (first["company"], first["title"], first["posted_at"]) == ("Enthought", "Senior Infrastructure Engineer", "2026-12-01")
    assert first["url"] == "https://careers.enthought.com/jobs/senior-infrastructure-engineer-2"
    assert first["locations"] == ["Tokyo, Japan", "HYBRID"]
    assert "We build scientific software." in first["description"]
    assert second["locations"] == ["Canada", "Remote(Canada)"]
    assert second["url"] == "https://news.ycombinator.com/item?id=102"


def test_company_without_its_batch_and_home_page_kept_apart():
    job = hackernews.parse(5, MESMER, None)
    assert (job["company"], job["title"], job["locations"]) == ("Mesmer", "Founding Engineer", ["Berlin", "ONSITE"])
    assert (job["url"], job["company_url"]) == ("https://news.ycombinator.com/item?id=5", "https://mesmer.example")


def test_other_header_forms():
    assert hackernews.parse(1, "Holepunch – Senior Node.js Software Engineer – 100% Remote Worldwide<p>Text", None)["company"] == "Holepunch"
    assert hackernews.parse(1, "Technical Sales Manager<p>Klara Systems | Remote (EST) | Full-time", None)["company"] == "Klara Systems"
    swapped = hackernews.parse(1, "Full Stack Engineer | Acme | NYC Onsite", None)
    assert (swapped["company"], swapped["title"]) == ("Acme", "Full Stack Engineer")
    assert hackernews.parse(1, "Hi all: sorry this did not hit the frontpage.", None) is None


def test_comments_missing_from_the_search_index_are_looked_up():
    http = FakeHttp(pages([101, 102, 103, 104], [(101, ENTHOUGHT)], i102={"id": 102, "text": QUALCOMM, "time": 1796140900},
                          i103={"id": 103, "deleted": True}, i104=None))
    listing = hackernews.fetch({}, http)
    assert [j["ext_id"] for j in listing[0]] == ["101", "102"] and listing[1] is True
    assert listing[0][1]["posted_at"] == "2026-12-01"


def test_search_index_down_still_reads_everything():
    data = pages([102], [], i102={"id": 102, "text": QUALCOMM, "time": 1796140900})
    data[f"{TEXTS}/10"] = FetchError("down", 503)
    assert len(hackernews.fetch({}, FakeHttp(data))[0]) == 1


def test_unread_comments_make_it_incomplete():
    listing = hackernews.fetch({}, FakeHttp(pages([101, 102], [(101, ENTHOUGHT)], i102=FetchError("down", 503))))
    assert len(listing[0]) == 1 and listing[1] is False and "1 not read" in listing.note
    assert hackernews.fetch({}, FakeHttp(pages([101, 102], [(101, ENTHOUGHT)])), {"max_lookups": 0})[1] is False


@pytest.mark.parametrize("change", [{f"{API}/user/whoishiring.json": []}, {f"{API}/user/whoishiring.json": {"submitted": []}},
                                    {f"{API}/item/10.json": {"title": "Ask HN: Who is hiring?"}}, {f"{TEXTS}/10": {"children": []}, f"{API}/item/101.json": None}])
def test_unexpected_answers_are_errors(change):
    with pytest.raises(FetchError):
        hackernews.fetch({}, FakeHttp({**pages([101], [(101, ENTHOUGHT)]), **change}))
