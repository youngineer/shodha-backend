"""Checks on the page's own files that need no browser."""
import re
from pathlib import Path

SITE = Path(__file__).parent.parent / "site"
PAGE = (SITE / "index.html").read_text()


def imports(name):
    found = re.findall(r'^import .* from "\./([\w.-]+)";', (SITE / name).read_text(), re.M)
    return {name}.union(*(imports(x) for x in found))


def test_every_module_is_preloaded_once():
    # app.js itself is loaded by its script tag. A module missing here costs one more round trip.
    assert sorted(re.findall(r'<link rel="modulepreload" href="([^"]+)">', PAGE)) == sorted(imports("app.js") - {"app.js"})


def test_every_filter_has_its_control_and_is_applied():
    script = (SITE / "app.js").read_text()
    names = [n for line in re.findall(r"^const (?:MAIN|MORE)_FIELDS = \[(.+)\];", script, re.M) for n in re.findall(r'"(\w+)"', line)]
    assert sorted(names) == sorted(re.findall(r'<select id="f-(\w+)"', PAGE))
    assert [n for n in names if f"f.{n}" not in script or f'$("f-{n}")' not in script] == []


def test_the_job_list_is_preloaded_the_way_it_is_fetched():
    # Without crossorigin the browser would not reuse it for fetch() and would download it twice.
    assert '<link rel="preload" href="data/jobs-index.json" as="fetch" crossorigin>' in PAGE
    assert '<link rel="preload" href="data/jobs-0.json" as="fetch" crossorigin>' in PAGE
