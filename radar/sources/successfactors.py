"""SAP SuccessFactors career sites, read from their public sitemap.

Most sitemaps list only addresses, so the title comes from the address and the text from the job's own page.
Some are RSS files that already hold every title, location and description.
/services/rss/job/ is not used: every site checked so far disallows /services/ in robots.txt.
"""
import re
import xml.etree.ElementTree as ET
from datetime import datetime
from html.parser import HTMLParser
from urllib.parse import unquote, urlsplit

from ..geo import PLACES
from ..http import FetchError
from ..util import html_to_text

_JOB = re.compile(r"^/(?:(?P<brand>[^/]+)/)?job/(?P<slug>[^/]+)/(?P<id>\d+)/?$")
_GOOGLE = "{http://base.google.com/ns/1.0}"


def _codes(location):
    """ "Hanoi, VN, 11312" ends in a country code, sometimes followed by a postcode. """
    found = [p for p in re.split(r"[,\s]+", location or "") if p in PLACES]
    return found[-1:]


def _raw(url, brand):
    parts = urlsplit((url or "").strip())
    match = _JOB.match(parts.path)
    if not match or brand and (match["brand"] or "").lower() != brand.lower():
        return None
    title = re.sub(r"[\s_-]+", " ", unquote(match["slug"])).strip()
    # US addresses end in a state and postcode: "Fremont-Senior-Engineer-CA-94536".
    place = re.sub(r" ([A-Z]{2}) \d{5}$", r", \1, US", title)
    return {"ext_id": match["id"], "title": title, "url": url.strip(), "path": parts.path, "locations": [], "fallback_locations": [place],
            "country_codes": [], "posted_at": None, "description": None, "title_from_url": True}


def parse_sitemap(text, brand=None):
    if "<!DOCTYPE" in text[:2000] or "<!ENTITY" in text[:2000]:
        raise FetchError("sitemap.xml is not a plain sitemap")
    try:
        root = ET.fromstring(text.strip())
    except ET.ParseError:
        raise FetchError("sitemap.xml could not be read") from None
    jobs = {}
    if root.tag == "rss":
        for item in root.iter("item"):
            raw = _raw(item.findtext("link"), brand)
            if not raw:
                continue
            place, title = (item.findtext(f"{_GOOGLE}location") or "").strip(), (item.findtext("title") or "").strip()
            raw.update(title=title.removesuffix(f"({place})").strip() or raw["title"], locations=[place] if place else [], country_codes=_codes(place),
                       description=html_to_text(item.findtext("description")) or None, title_from_url=False)
            jobs[raw["ext_id"]] = raw
    elif root.tag.endswith("urlset"):
        for node in root.iter():
            if node.tag.endswith("}loc") and (raw := _raw(node.text, brand)):
                jobs[raw["ext_id"]] = raw
    else:
        raise FetchError("sitemap.xml is not a job sitemap")
    return list(jobs.values())


def fetch(company, http, config=None):
    return parse_sitemap(http.get_text(f"https://{company['host']}/sitemap.xml"), company.get("path")), True


class _Page(HTMLParser):
    """Collects the labelled fields of a job page. Employers arrange these pages differently, so nothing is required."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.meta, self.fields = {}, []  # fields: [name, html, language]
        self._label, self._name, self._depth, self._in_label = "", None, 0, False

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        if tag == "meta":
            self.meta[a.get("itemprop") or a.get("property") or a.get("name")] = a.get("content", "")
        if self._name is not None:
            self._depth += tag == "span"
            self.fields[-1][1] += f"<{tag}>"
            return
        if tag != "span":
            return
        classes = a.get("class", "")
        if "joblayouttoken-label" in classes:
            self._label, self._in_label = "", True
            return
        name = None
        if a.get("itemprop") in ("title", "description"):
            name = a["itemprop"]
        elif "jobdescription" in classes.split():
            name = "description"
        elif "jobGeoLocation" in classes:
            name = "location"
        elif "rtltextaligneligible" in classes:
            name = self._label.strip(" :\n\t\xa0").lower() or "text"
        if name:
            self._name, self._depth, self._label = name, 1, ""
            self.fields.append([name, "", a.get("lang", "")])

    def handle_endtag(self, tag):
        if self._in_label and tag == "span":
            self._in_label = False
        elif self._name is not None:
            self._depth -= tag == "span"
            if self._depth <= 0:
                self._name = None
            else:
                self.fields[-1][1] += f"</{tag}>"

    def handle_data(self, data):
        if self._in_label:
            self._label += data
        elif self._name is not None:
            self.fields[-1][1] += data.replace("&", "&amp;").replace("<", "&lt;")


def _date(text, language=""):
    text = re.sub(r"\s+", " ", text or "").strip()
    numeric = ("%m/%d/%Y", "%m/%d/%y") if language == "en-US" else ("%d/%m/%Y", "%d/%m/%y")
    for form in (*numeric, "%a %b %d %H:%M:%S %Z %Y", "%d %b %Y", "%b %d, %Y", "%Y-%m-%d", "%d-%b-%Y"):
        try:
            return datetime.strptime(text, form).strftime("%Y-%m-%d")
        except ValueError:
            pass
    return None


def parse_job(html):
    page = _Page()
    page.feed(html)
    fields = [(name, html_to_text(value)) for name, value, _ in page.fields]
    description = next((v for n, v in fields if n == "description" and v), None) or max((v for _, v in fields), key=len, default="")
    title = next((v for n, v in fields if n == "title" and v), None) or page.meta.get("og:title") or ""
    places = [v for n, v in fields if len(v) < 200 and re.search(r"\b(?:location|city|country|country/region)\b", n) and "\n" not in v]
    if not places and page.meta.get("streetAddress"):
        places = [page.meta["streetAddress"]]
    dates = [_date(page.meta.get("datePosted"))] + [_date(html_to_text(v), language) for n, v, language in page.fields if re.search(r"\bpost(?:ing|ed)?\b", n)]
    return {
        "display_title": re.sub(r"\s+", " ", title).strip(),
        "locations": list(dict.fromkeys(places)),
        "country_codes": list(dict.fromkeys(c for p in places for c in _codes(p))),
        "posted_at": next((d for d in dates if d), None),
        "description": description,
        "open": True,
    }


def describe(company, http, path):
    return parse_job(http.get_text(f"https://{company['host']}{path}"))
