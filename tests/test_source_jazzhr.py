import pytest

from radar.http import FetchError
from radar.sources import jazzhr

ACME = {"name": "Acme", "source": "jazzhr", "slug": "acme"}


def job(number="job_20261112163910_EKP6ALGOS3JYYYOO", status="Open", city="Milpitas"):
    return f"""<job><id><![CDATA[{number}]]></id><internalcode><![CDATA[E-12]]></internalcode><status><![CDATA[{status}]]></status>
<title><![CDATA[Embedded & FPGA Engineer]]></title><department><![CDATA[Engineering]]></department>
<url><![CDATA[https://acme.applytojob.com/apply/iz7Z94U1bg/Embedded-FPGA-Engineer]]></url><city><![CDATA[{city}]]></city><state><![CDATA[CA]]></state>
<country><![CDATA[United States]]></country><postalcode><![CDATA[95035]]></postalcode><description><![CDATA[<p>Write&nbsp;VHDL \x0b&amp; C.</p>]]></description>
<type><![CDATA[Full Time]]></type><experience><![CDATA[Entry Level]]></experience><buttons><![CDATA[<script src="//x"></script>]]></buttons></job>"""


def feed(*jobs):
    return ('<?xml version="1.0" encoding="utf-8"?>\n<jobs><publisher>JazzHR</publisher><publisherurl>http://app.jazz.co</publisherurl>'
            f'<company><![CDATA[Acme]]></company>{"".join(jobs)}</jobs>')


class FakeHttp:
    def __init__(self, text):
        self.text, self.asked = text, []

    def get_text(self, url):
        self.asked.append(url)
        return self.text


def test_job():
    http = FakeHttp(feed(job(), job("job_2"), job("job_3", status="Closed")))
    jobs, complete = jazzhr.fetch(ACME, http)
    assert complete and len(jobs) == 2 and http.asked == ["https://app.jazz.co/feeds/export/jobs/acme"]
    assert jobs[0] == {"ext_id": "job_20261112163910_EKP6ALGOS3JYYYOO", "title": "Embedded & FPGA Engineer",
                       "url": "https://acme.applytojob.com/apply/iz7Z94U1bg/Embedded-FPGA-Engineer", "locations": ["Milpitas, CA, United States"],
                       "country_codes": [], "posted_at": None, "description": "Write VHDL & C.", "req_id": "E-12"}


def test_an_abandoned_board_is_not_proof_that_the_jobs_are_gone():
    listing = jazzhr.fetch(ACME, FakeHttp(feed()))
    assert (listing[0], listing[1]) == ([], False) and listing.note


@pytest.mark.parametrize("text", ["<html>", "", "<jobs/>", "<rss><channel/></rss>", '<!DOCTYPE x [<!ENTITY a "b">]><jobs/>', feed("<job><id>1</id></job>")])
def test_other_answers_are_errors(text):
    with pytest.raises(FetchError):
        jazzhr.fetch(ACME, FakeHttp(text))
