"""Offline tests for search: HTTP is mocked, Claude is faked."""

import json
from pathlib import Path

import httpx

from agenticjobsearch import search, sources, sponsorship
from agenticjobsearch.models import FitReport

GH = {"jobs": [
    {"title": "Senior Solutions Engineer", "absolute_url": "https://gh/1", "location": {"name": "New York, NY"},
     "content": "&lt;p&gt;Python, APIs. We sponsor visas.&lt;/p&gt;", "updated_at": "2026-12-10T00:00:00Z"},
    {"title": "Sales Engineer", "absolute_url": "https://gh/2", "location": {"name": "New York, NY"},
     "content": "&lt;p&gt;We are unable to sponsor visas for this role.&lt;/p&gt;", "updated_at": "2026-12-11T00:00:00Z"},
    {"title": "Software Engineer", "absolute_url": "https://gh/3", "location": {"name": "New York, NY"},
     "content": "x", "updated_at": "2026-12-11T00:00:00Z"},
]}
LEVER = [{"text": "Forward Deployed Engineer", "hostedUrl": "https://lever/1",
          "categories": {"location": "San Francisco"}, "workplaceType": "remote",
          "descriptionPlain": "Embed with customers.", "lists": [{"text": "Requirements", "content": "<li>Python</li>"}]}]
ASHBY = {"jobs": [{"title": "Solutions Architect", "jobUrl": "https://ashby/1", "location": "London",
                   "isRemote": False, "descriptionPlain": "UK role", "publishedAt": "2026-12-01"}]}


def handler(request: httpx.Request) -> httpx.Response:
    host = request.url.host
    if "greenhouse" in host:
        return httpx.Response(200, json=GH)
    if "lever" in host:
        return httpx.Response(200, json=LEVER)
    if "ashby" in host:
        return httpx.Response(200, json=ASHBY)
    return httpx.Response(404)


def client():
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_each_ats_parses():
    gh = sources.fetch_company(sources.Company("G", "greenhouse", "g"), client())
    assert gh[0].title == "Senior Solutions Engineer" and "Python" in gh[0].description and "<p>" not in gh[0].description
    lv = sources.fetch_company(sources.Company("L", "lever", "l"), client())
    assert lv[0].remote and "Python" in lv[0].description
    ab = sources.fetch_company(sources.Company("A", "ashby", "a"), client())
    assert ab[0].location == "London" and not ab[0].remote


def test_posting_signal():
    assert sponsorship.posting_signal("We are unable to sponsor H-1B visas.") == "not_offered"
    assert sponsorship.posting_signal("Must be authorized to work in the US without sponsorship.") == "not_offered"
    assert sponsorship.posting_signal("Visa sponsorship is available.") == "offered"
    assert sponsorship.posting_signal("Great benefits.") == "not_mentioned"


def test_sponsor_history(tmp_path):
    f = tmp_path / "h1b.csv"
    f.write_text("Employer,Initial Approval\nDATADOG INC,120\nAcme LLC,0\n")
    h = sponsorship.load_sponsor_history(f)
    assert sponsorship.history_for("Datadog", h) == 120
    assert sponsorship.history_for("Unknown Co", h) == 0
    assert sponsorship.history_for("Datadog", {}) is None


def test_search_end_to_end(tmp_path, monkeypatch):
    cfg = tmp_path / "search.toml"
    cfg.write_text("""
[search]
titles = ["Solutions Engineer", "Sales Engineer", "Forward Deployed", "Solutions Architect"]
locations = ["New York"]
include_remote = true
needs_sponsorship = true
max_to_score = 10
min_score = 50
[[companies]]
name = "G"
ats = "greenhouse"
slug = "g"
[[companies]]
name = "L"
ats = "lever"
slug = "l"
[[companies]]
name = "A"
ats = "ashby"
slug = "a"
""")
    real = httpx.Client
    monkeypatch.setattr(search.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler)))
    calls = []

    def scorer(resume, job):
        calls.append(job)
        return FitReport(company="x", role="y", score=90 if "Forward" in job else 70, verdict="strong",
                         summary="s", requirements=[], talking_points=[], gaps=[],
                         sponsorship="not_mentioned", sponsorship_evidence="")

    cache = tmp_path / "cache.json"
    rows = search.run_search(str(cfg), "resume", scorer, cache_path=cache, log=lambda m: None)
    # Software Engineer (title), Sales Engineer (no sponsorship) and London (location) are filtered out
    assert [r.job.title for r in rows] == ["Forward Deployed Engineer", "Senior Solutions Engineer"]
    assert len(calls) == 2 and len(json.loads(cache.read_text())) == 2
    # Second run uses the cache: no new Claude calls
    search.run_search(str(cfg), "resume", scorer, cache_path=cache, log=lambda m: None)
    assert len(calls) == 2
    assert "| 1 | 90 strong |" in search.table(rows)
