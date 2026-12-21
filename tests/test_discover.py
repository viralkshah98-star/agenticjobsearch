"""Offline tests for company discovery: HTTP is mocked."""

from datetime import date

import httpx
from openpyxl import Workbook

from agenticjobsearch import discover, search


def rows():
    base = {"CASE_STATUS": "Certified", "VISA_CLASS": "H-1B", "WORKSITE_STATE": "NY"}
    return [
        {**base, "JOB_TITLE": "Senior Solutions Engineer", "EMPLOYER_NAME": "Wiz, Inc."},
        {**base, "JOB_TITLE": "Sales Engineer", "EMPLOYER_NAME": "WIZ INC"},
        {**base, "JOB_TITLE": "GRC Manager", "EMPLOYER_NAME": "Vanta Inc.", "WORKSITE_STATE": "CA"},
        {**base, "JOB_TITLE": "Forward Deployed Engineer", "EMPLOYER_NAME": "Acme Labs LLC",
         "CASE_STATUS": "Withdrawn"},
        {**base, "JOB_TITLE": "Software Engineer", "EMPLOYER_NAME": "BigCo"},
        {**base, "JOB_TITLE": "Solutions Engineer", "EMPLOYER_NAME": "Remote Co", "WORKSITE_STATE": "TX"},
        {**base, "JOB_TITLE": "Solutions Engineer", "EMPLOYER_NAME": "Remote Co", "WORKSITE_STATE": "TX"},
        {**base, "JOB_TITLE": "Solutions Engineer", "EMPLOYER_NAME": "Remote Co", "WORKSITE_STATE": "TX"},
    ]


def test_norm_and_slugs():
    assert discover.norm_name("Wiz, Inc.") == "wiz"
    assert discover.norm_name("The Trade Desk, Inc") == "trade desk"
    assert discover.slug_candidates("The Trade Desk, Inc")[:2] == ["tradedesk", "trade-desk"]
    assert "abnormal" in discover.slug_candidates("Abnormal Security Corporation")
    assert "wizinc" in discover.slug_candidates("Wiz Inc")


def test_rank_employers_prefers_local_and_counts_titles():
    emps = discover.rank_employers(rows(), discover.DEFAULT_TITLE_PATTERNS)
    # Wiz: 2 NY filings; Remote Co: 3 filings but none in NY/NJ; Vanta: 1 in CA.
    assert [(e.name, e.filings, e.local) for e in emps] == [
        ("Wiz, Inc.", 2, 2), ("Remote Co", 3, 0), ("Vanta Inc.", 1, 0)]


def test_read_xlsx(tmp_path):
    wb = Workbook()
    ws = wb.active
    cols = ["CASE_NUMBER", "CASE_STATUS", "VISA_CLASS", "JOB_TITLE", "EMPLOYER_NAME", "WORKSITE_STATE"]
    ws.append(cols)
    for r in rows():
        ws.append(["I-1"] + [r[c] for c in cols[1:]])
    path = tmp_path / "lca.xlsx"
    wb.save(path)
    got = list(discover.read_lca_rows(path))
    assert len(got) == len(rows()) and got[0]["EMPLOYER_NAME"] == "Wiz, Inc." and "CASE_NUMBER" not in got[0]


def test_candidate_urls_newest_first():
    urls = discover.candidate_urls(date(2026, 12, 16))  # FY2027 started Oct 1, 2026
    assert urls[0].endswith("FY27Q4/LCA_Disclosure_Data_FY2027_Q4.xlsx")
    assert any(u.endswith("pdfs/LCA_Disclosure_Data_FY2026_Q4.xlsx") for u in urls)


def board_handler(request: httpx.Request) -> httpx.Response:
    url = str(request.url)
    if url == "https://boards-api.greenhouse.io/v1/boards/wiz":
        return httpx.Response(200, json={"name": "Wiz"})
    if url == "https://boards-api.greenhouse.io/v1/boards/wiz/jobs":
        return httpx.Response(200, json={"jobs": [{}, {}]})
    if url == "https://boards-api.greenhouse.io/v1/boards/remoteco":
        return httpx.Response(200, json={"name": "Totally Different Corp"})  # name mismatch: ignored
    if url.startswith("https://api.ashbyhq.com/posting-api/job-board/vanta"):
        return httpx.Response(200, json={"jobs": [{"title": "x"}]})
    return httpx.Response(404)


def test_match_boards_and_toml_roundtrip(tmp_path):
    emps = discover.rank_employers(rows(), discover.DEFAULT_TITLE_PATTERNS)
    client = httpx.Client(transport=httpx.MockTransport(board_handler))
    found = discover.match_boards(emps, client)
    assert [(f.ats, f.slug, f.filings) for f in found] == [("greenhouse", "wiz", 2), ("ashby", "vanta", 1)]

    (tmp_path / "companies.discovered.toml").write_text(discover.to_toml(found, "test.xlsx"))
    cfg = tmp_path / "search.toml"
    cfg.write_text('[search]\ntitles = ["Solutions Engineer"]\ncompany_files = ["companies.discovered.toml"]\n'
                   '[[companies]]\nname = "Wiz"\nats = "greenhouse"\nslug = "wiz"\n')
    _, companies = search.load_config(cfg)
    # Wiz appears in both files but is kept once; Vanta comes from the discovered file with its filings.
    assert [(c.slug, c.h1b_filings) for c in companies] == [("wiz", None), ("vanta", 1)]


def test_watchlist_finds_boards_and_lists_missing(tmp_path):
    names = tmp_path / "watchlist.txt"
    names.write_text("# targets\nWiz\nVanta  # dream\n\nwiz\nNoBoard Co\n")
    assert discover.read_watchlist(names) == ["Wiz", "Vanta", "NoBoard Co"]
    out = tmp_path / "companies.watchlist.toml"
    client = httpx.Client(transport=httpx.MockTransport(board_handler))
    found, missing = discover.watchlist(names, out, client=client, log=lambda m: None)
    assert [(f.ats, f.slug) for f in found] == [("greenhouse", "wiz"), ("ashby", "vanta")]
    assert missing == ["NoBoard Co"]
    text = out.read_text()
    assert "#   NoBoard Co" in text and "h1b_filings" not in text

    cfg = tmp_path / "search.toml"
    cfg.write_text('[search]\ntitles = ["Solutions Engineer"]\ncompany_files = ["companies.watchlist.toml"]\n')
    _, companies = search.load_config(cfg)
    assert [(c.ats, c.slug, c.h1b_filings) for c in companies] == [("ashby", "vanta", None), ("greenhouse", "wiz", None)]
