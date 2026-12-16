"""Offline tests for search: HTTP is mocked, Claude is faked."""

import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import httpx

from agenticjobsearch import search, shortlist, sources, sponsorship
from agenticjobsearch.budget import Budget
from agenticjobsearch.claude import cost_of
from agenticjobsearch.models import FitReport, Triage

GH = {"jobs": [
    {"title": "Senior Solutions Engineer", "absolute_url": "https://gh/1", "location": {"name": "New York, NY"},
     "content": "&lt;p&gt;Python, APIs, cloud security. We sponsor visas.&lt;/p&gt;", "updated_at": "2026-12-10T00:00:00Z"},
    {"title": "Sales Engineer", "absolute_url": "https://gh/2", "location": {"name": "New York, NY"},
     "content": "&lt;p&gt;We are unable to sponsor visas for this role.&lt;/p&gt;", "updated_at": "2026-12-11T00:00:00Z"},
    {"title": "Software Engineer", "absolute_url": "https://gh/3", "location": {"name": "New York, NY"},
     "content": "x", "updated_at": "2026-12-11T00:00:00Z"},
]}
LEVER = [{"text": "Forward Deployed Engineer", "hostedUrl": "https://lever/1",
          "categories": {"location": "San Francisco"}, "workplaceType": "remote",
          "descriptionPlain": "Embed with customers deploying AI agents.", "lists": [{"text": "Requirements", "content": "<li>Python</li>"}]}]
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


CONFIG = """
[search]
titles = ["Solutions Engineer", "Sales Engineer", "Forward Deployed", "Solutions Architect"]
locations = ["New York"]
include_remote = true
max_age_days = 0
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
"""


def report(score, track="security"):
    return FitReport(company="x", role="y", score=score, verdict="strong", summary="s", requirements=[],
                     talking_points=[], gaps=["g1"], sponsorship="not_mentioned", sponsorship_evidence="",
                     resume_track=track, track_confidence=0.9)


def fakes(calls):
    def triage_fn(job):
        calls["triage"].append(job)
        return Triage(relevant=True, score=80 if "Forward" in job else 60, resume_track="security", reason="r")

    def score_fn(items):
        calls["score"].append(list(items))
        return {k: report(90 if "Forward" in job else 70, track) for k, (track, job) in items.items()}
    return triage_fn, score_fn


def mock_http(monkeypatch):
    real = httpx.Client
    monkeypatch.setattr(search.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler)))


def test_search_end_to_end(tmp_path, monkeypatch):
    cfg = tmp_path / "search.toml"
    cfg.write_text(CONFIG)
    mock_http(monkeypatch)
    calls = {"triage": [], "score": []}
    triage_fn, score_fn = fakes(calls)
    run = lambda **kw: search.run_search(str(cfg), triage_fn=triage_fn, score_fn=score_fn,
                                         state_dir=tmp_path, log=lambda m: None, **kw)
    rows = run()
    # Software Engineer (title), Sales Engineer (no sponsorship) and London (location) are filtered out
    assert [r.job.title for r in rows] == ["Forward Deployed Engineer", "Senior Solutions Engineer"]
    assert len(calls["triage"]) == 2 and len(calls["score"]) == 1 and len(calls["score"][0]) == 2
    cache = json.loads((tmp_path / "cache.json").read_text())
    assert len(cache["triage"]) == 2 and len(cache["score"]) == 2
    # Second run uses the cache: no new Claude calls
    run()
    assert len(calls["triage"]) == 2 and len(calls["score"]) == 1
    # Roles already shortlisted are skipped
    assert [r.job.title for r in run(exclude_urls={"https://lever/1"})] == ["Senior Solutions Engineer"]
    assert "| 1 | 90 strong | security |" in search.table(rows)


def test_only_top_triaged_roles_are_scored(tmp_path, monkeypatch):
    cfg = tmp_path / "search.toml"
    cfg.write_text(CONFIG.replace("max_to_score = 10", "max_to_score = 1"))
    mock_http(monkeypatch)
    calls = {"triage": [], "score": []}
    triage_fn, score_fn = fakes(calls)
    rows = search.run_search(str(cfg), triage_fn=triage_fn, score_fn=score_fn, state_dir=tmp_path,
                             log=lambda m: None)
    assert [r.job.title for r in rows] == ["Forward Deployed Engineer"]  # highest triage score
    assert len(calls["score"][0]) == 1


def test_budget_cap_stops_claude_calls(tmp_path, monkeypatch):
    cfg = tmp_path / "search.toml"
    cfg.write_text(CONFIG)
    mock_http(monkeypatch)
    budget = Budget(tmp_path / "spend.json", monthly_limit=1.0)
    budget.charge(0.999)  # almost spent
    calls = {"triage": [], "score": []}
    triage_fn, score_fn = fakes(calls)
    rows = search.run_search(str(cfg), triage_fn=triage_fn, score_fn=score_fn, budget=budget,
                             state_dir=tmp_path, log=lambda m: None)
    assert rows == [] and calls == {"triage": [], "score": []}


def test_budget_ledger(tmp_path):
    b = Budget(tmp_path / "s.json", 10, month="2026-12")
    b.charge(2.5)
    b2 = Budget(tmp_path / "s.json", 10, month="2026-12")
    assert b2.spent == 2.5 and b2.allow(7.5) and not b2.allow(7.6)
    assert Budget(tmp_path / "s.json", 10, month="2027-01").spent == 0


def test_cost_of():
    u = SimpleNamespace(input_tokens=1_000_000, output_tokens=100_000)
    assert round(cost_of("claude-haiku-5-5", u), 4) == 0.15
    assert round(cost_of("claude-opus-5-5", u, batch=True), 4) == 3.0


def test_filters():
    p = search.Prefs(titles=["Solutions Engineer", "GRC"], exclude_titles=["Solutions Architect", "Analyst"],
                     locations=["New York"], max_age_days=30)
    mk = lambda title, desc="security", loc="New York, NY", posted="2026-12-10": sources.Job(
        "C", title, loc, f"u/{title}{loc}{posted}", desc, posted=posted)
    jobs = [mk("Senior Solutions Engineer"), mk("Solutions Architect"), mk("GRC Manager", "compliance"),
            mk("GRC Analyst"), mk("Solutions Engineer", "payments only"), mk("Solutions Engineer", posted="2026-10-01"),
            mk("Solutions Engineer", loc="Austin, TX")]
    kept = search.prefilter(jobs, p, today=date(2026, 12, 15))
    assert [j.title for j in kept] == ["Senior Solutions Engineer", "GRC Manager"]
    dup = [mk("Senior Solutions Engineer"), mk("Senior Solutions Engineer", posted="2026-12-11")]
    assert len(search.dedup(dup)) == 1


def test_digest_escapes_job_text():
    job = sources.Job("Evil <Co>", "Solutions Engineer", "NYC", "https://x/1?a=1&b=2", "d")
    r = search.Ranked(job, report(88, "grc"), "not_mentioned", None)
    r.report.track_confidence = 0.5
    subject, text, page = shortlist.digest([r], "https://sheet", "Claude cost this run: $0.10.")
    assert "1 new role" in subject and "GRC / Compliance (please check)" in text
    assert "<Co>" not in page and "&lt;Co&gt;" in page and "$0.10" in page
    row = shortlist.to_rows([r], today=date(2026, 12, 15))[0]
    assert row[:3] == ["2026-12-15", "Evil <Co>", "Solutions Engineer"] and row[5] == "88"
    assert len(row) == len(shortlist.HEADER)


def test_remote_roles_limited_to_other_states_are_dropped():
    p = search.Prefs(titles=["Solutions Engineer"], locations=["New York"], domain_keywords=[], max_age_days=0)
    mk = lambda loc: sources.Job("C", "Solutions Engineer", loc, f"u/{loc}", "d", remote=True)
    jobs = [mk("Illinois, USA, Remote; Iowa, USA, Remote"), mk("Remote - US"), mk("San Francisco"),
            mk("Remote, Texas"), mk("Texas; New York, NY")]
    assert [j.location for j in search.prefilter(jobs, p)] == ["Remote - US", "San Francisco", "Texas; New York, NY"]


def test_tracker_cross_check(tmp_path, monkeypatch):
    from agenticjobsearch.tracker import AppliedIndex
    idx = AppliedIndex([
        {"Company": "G", "Position": "Sr. Solutions Engineer", "JD Link": "", "H1B Sponsorship": "Unknown"},
        {"Company": "Service Now (Veza & Armis)", "Position": "SE", "JD Link": "", "H1B Sponsorship": "Confirmed no"},
        {"Company": "L", "Position": "Something else", "JD Link": "https://lever/1?src=x", "H1B Sponsorship": "Confirmed yes"},
    ])
    assert idx.applied("G", "Senior Solutions Engineer")  # "Sr." and "Senior" are the same role
    assert idx.applied("G", "Sr. Solutions Engineer, NYC")
    assert not idx.applied("G", "GRC Manager") and not idx.applied("Other Co", "Sr. Solutions Engineer")
    assert idx.applied("Other", "x", "https://lever/1") and not idx.applied("Other", "x", "https://lever/2")
    assert idx.says_no("ServiceNow") and idx.says_yes("L") and not idx.says_no("G")

    cfg = tmp_path / "search.toml"
    cfg.write_text(CONFIG)
    mock_http(monkeypatch)
    calls = {"triage": [], "score": []}
    triage_fn, score_fn = fakes(calls)
    idx = AppliedIndex([{"Company": "G", "Position": "Senior Solutions Engineer"},
                        {"Company": "L", "Position": "x", "H1B Sponsorship": "Confirmed yes"}])
    rows = search.run_search(str(cfg), triage_fn=triage_fn, score_fn=score_fn, state_dir=tmp_path,
                             log=lambda m: None, applied=idx)
    assert [r.job.title for r in rows] == ["Forward Deployed Engineer"] and rows[0].boost == 5


def test_align_to_existing_sheet_header():
    existing = ["Date", "Company", "Position", "Fit Score", "Resume Track", "Sponsorship Signal", "Rationale",
                "Gaps", "JD Link", "Your Decision", "Skip Reason"]
    row = ["2026-12-16", "Wiz", "SE", "NYC", "https://x", "88", "Security SE / FDE", "offered", "why", "gap", "", ""]
    header, cells = shortlist.align([row], existing)
    assert header == existing + ["Location"]
    got = dict(zip(header, cells[0]))
    assert got["JD Link"] == "https://x" and got["Fit Score"] == "88" and got["Location"] == "NYC"
    assert got["Rationale"] == "why" and got["Your Decision"] == ""
