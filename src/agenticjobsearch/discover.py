"""`ajs discover-companies`: grow the company list from public H-1B (LCA) filings.

1. Download the Department of Labor's LCA disclosure file (every H-1B Labor Condition
   Application, with employer, job title and worksite).
2. Keep certified H-1B filings whose job title matches your target roles.
3. Rank employers by those filings (NY/NJ worksites first).
4. For each employer, guess its careers-page name and check Greenhouse, Ashby and Lever.
5. Write the employers that answer to a TOML file the daily search reads.

Every company found this way has recently sponsored H-1B workers for a role like yours.
"""

from __future__ import annotations

import re
import sys
import tempfile
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date
from difflib import SequenceMatcher
from pathlib import Path
from typing import Callable, Iterable

import httpx

PERFORMANCE_PAGE = "https://www.dol.gov/agencies/eta/foreign-labor/performance"
DOL_BASE = "https://www.dol.gov/sites/dolgov/files/ETA/oflc/pdfs/"
BROWSER_UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) agenticjobsearch/0.4"}

DEFAULT_TITLE_PATTERNS = [
    r"solutions? engineer", r"sales engineer", r"forward[- ]deployed", r"pre-?sales", r"solutions? consultant",
    r"\bgrc\b", r"governance,? risk", r"risk (and|&) compliance", r"customer success engineer",
]
SUFFIXES = {"inc", "incorporated", "llc", "l l c", "corp", "corporation", "co", "company", "ltd", "limited", "pbc",
            "lp", "llp", "plc", "the", "usa", "us", "america", "holdings", "group", "na"}
SOFT_SUFFIXES = {"technologies", "technology", "labs", "software", "systems", "security", "ai", "io", "hq"}


@dataclass
class Employer:
    name: str
    filings: int
    local: int  # filings at NY/NJ worksites


@dataclass
class Found:
    name: str
    ats: str
    slug: str
    filings: int
    open_roles: int


# --- Step 1: find and read the LCA file ----------------------------------------------------------

def candidate_urls(today: date | None = None) -> list[str]:
    """Likely URLs for the newest LCA disclosure files, newest first.

    DOL publishes one cumulative file per fiscal-year quarter (the fiscal year starts Oct 1).
    """
    today = today or date.today()
    fy = today.year + (1 if today.month >= 10 else 0)
    urls = []
    for y in (fy, fy - 1):
        for q in (4, 3, 2, 1):
            name = f"LCA_Disclosure_Data_FY{y}_Q{q}.xlsx"
            urls += [f"{DOL_BASE}FY{y % 100}Q{q}/{name}", f"{DOL_BASE}{name}"]
    return urls


def find_lca_urls(client: httpx.Client, today: date | None = None) -> list[str]:
    """Links found on DOL's performance page first, then the usual naming pattern."""
    found = []
    try:
        page = client.get(PERFORMANCE_PAGE).text
        for href in re.findall(r'href="([^"]*LCA_Disclosure_Data[^"]*\.xlsx)"', page, re.IGNORECASE):
            found.append(href if href.startswith("http") else "https://www.dol.gov" + href)
    except httpx.HTTPError:
        pass
    found.sort(key=lambda u: re.findall(r"FY(\d{4})_Q(\d)", u) or [("0", "0")], reverse=True)
    return list(dict.fromkeys(found + candidate_urls(today)))


def download(url: str, client: httpx.Client, dest: Path) -> bool:
    with client.stream("GET", url) as r:
        if r.status_code != 200 or "html" in r.headers.get("content-type", ""):
            return False
        with dest.open("wb") as f:
            for chunk in r.iter_bytes(1 << 20):
                f.write(chunk)
    return True


def read_lca_rows(path: Path) -> Iterable[dict[str, str]]:
    """Yield rows of an LCA .xlsx (or .csv) with only the columns we need."""
    want = {"CASE_STATUS", "VISA_CLASS", "JOB_TITLE", "EMPLOYER_NAME", "WORKSITE_STATE"}
    if path.suffix.lower() == ".csv":
        import csv
        with path.open(newline="", encoding="utf-8-sig", errors="replace") as f:
            for row in csv.DictReader(f):
                yield {k.upper(): (v or "") for k, v in row.items() if k and k.upper() in want}
        return
    from openpyxl import load_workbook

    wb = load_workbook(path, read_only=True, data_only=True)
    rows = wb.worksheets[0].iter_rows(values_only=True)
    header = [str(h or "").strip().upper() for h in next(rows)]
    idx = {h: i for i, h in enumerate(header) if h in want}
    missing = want - set(idx)
    if missing:
        raise ValueError(f"{path.name}: missing columns {sorted(missing)}")
    for row in rows:
        yield {h: str(row[i] or "") for h, i in idx.items()}
    wb.close()


# --- Step 2-3: pick and rank employers -------------------------------------------------------------

def rank_employers(rows: Iterable[dict[str, str]], title_patterns: list[str],
                   local_states: tuple[str, ...] = ("NY", "NJ")) -> list[Employer]:
    pat = re.compile("|".join(title_patterns), re.IGNORECASE)
    total, local = Counter(), Counter()
    display: dict[str, Counter] = defaultdict(Counter)
    for r in rows:
        if not r.get("CASE_STATUS", "").lower().startswith("certified"):
            continue
        if r.get("VISA_CLASS", "H-1B").upper() not in ("H-1B", "H1B"):
            continue
        if not pat.search(r.get("JOB_TITLE", "")):
            continue
        name = r.get("EMPLOYER_NAME", "").strip()
        key = norm_name(name)
        if not key:
            continue
        total[key] += 1
        display[key][name] += 1
        if r.get("WORKSITE_STATE", "").strip().upper() in local_states:
            local[key] += 1
    out = [Employer(display[k].most_common(1)[0][0], n, local[k]) for k, n in total.items()]
    return sorted(out, key=lambda e: (e.local > 0, e.filings), reverse=True)


# --- Step 4: match employers to job boards --------------------------------------------------------

def norm_name(name: str) -> str:
    """'Wiz, Inc.' -> 'wiz'; 'The Trade Desk, Inc' -> 'trade desk'."""
    words = re.sub(r"[^a-z0-9& ]+", " ", name.lower().replace("&", " and ")).split()
    while words and words[-1] in SUFFIXES:
        words.pop()
    while words and words[0] == "the":
        words.pop(0)
    return " ".join(words)


def slug_candidates(name: str) -> list[str]:
    words = norm_name(name).split()
    if not words:
        return []
    core = list(words)
    while len(core) > 1 and core[-1] in SOFT_SUFFIXES:
        core.pop()
    raw = re.sub(r"[^a-z0-9]", "", name.lower())
    cands = ["".join(words), "-".join(words), "".join(core), "-".join(core), raw]
    return [c for c in dict.fromkeys(cands) if len(c) >= 3]


def _similar(a: str, b: str) -> bool:
    a, b = norm_name(a).replace(" ", ""), norm_name(b).replace(" ", "")
    return bool(a and b) and (a in b or b in a or SequenceMatcher(None, a, b).ratio() >= 0.8)


def probe(employer: Employer, client: httpx.Client) -> Found | None:
    """Return the first job board that answers for this employer, or None."""
    for slug in slug_candidates(employer.name):
        try:
            r = client.get(f"https://boards-api.greenhouse.io/v1/boards/{slug}")
            if r.status_code == 200 and _similar(r.json().get("name", ""), employer.name):
                jobs = client.get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs").json().get("jobs", [])
                return Found(r.json().get("name") or employer.name, "greenhouse", slug, employer.filings, len(jobs))
            r = client.get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}")
            if r.status_code == 200 and r.json().get("jobs"):
                return Found(employer.name, "ashby", slug, employer.filings, len(r.json()["jobs"]))
            r = client.get(f"https://api.lever.co/v0/postings/{slug}", params={"mode": "json", "limit": 100})
            if r.status_code == 200 and isinstance(r.json(), list) and r.json():
                return Found(employer.name, "lever", slug, employer.filings, len(r.json()))
        except (httpx.HTTPError, ValueError):
            continue
    return None


def match_boards(employers: list[Employer], client: httpx.Client, workers: int = 12,
                 log: Callable[[str], None] = lambda m: None) -> list[Found]:
    found: list[Found] = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for i, f in enumerate(pool.map(lambda e: probe(e, client), employers), 1):
            if f:
                found.append(f)
            if i % 100 == 0:
                log(f"Checked {i} of {len(employers)} employers; {len(found)} job boards found.")
    seen, out = set(), []
    for f in found:
        if (f.ats, f.slug) not in seen:
            seen.add((f.ats, f.slug))
            out.append(f)
    return out


# --- Step 5: write the TOML -----------------------------------------------------------------------

def _q(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def to_toml(found: list[Found], source: str) -> str:
    lines = [f"# Generated by `ajs discover-companies` on {date.today().isoformat()} from {source}.",
             "# Employers with certified H-1B filings for roles like yours, whose careers page is on",
             "# Greenhouse, Ashby or Lever. Regenerated monthly; add your own companies to search.example.toml.", ""]
    for f in sorted(found, key=lambda f: -f.filings):
        lines += ["[[companies]]", f"name = {_q(f.name)}", f"ats = {_q(f.ats)}", f"slug = {_q(f.slug)}",
                  f"h1b_filings = {f.filings}", ""]
    return "\n".join(lines)


def discover(out: Path, *, lca: str | None = None, title_patterns: list[str] | None = None,
             max_employers: int = 600, log: Callable[[str], None] = lambda m: print(m, file=sys.stderr)) -> list[Found]:
    with httpx.Client(timeout=120, headers=BROWSER_UA, follow_redirects=True) as client:
        if lca and not lca.startswith("http"):
            path, source = Path(lca), Path(lca).name
        else:
            tmp = Path(tempfile.mkdtemp()) / "lca.xlsx"
            path, source = tmp, ""
            for url in ([lca] if lca else find_lca_urls(client)):
                log(f"Trying {url}")
                try:
                    if download(url, client, tmp):
                        source = url.rsplit("/", 1)[-1]
                        break
                except httpx.HTTPError as exc:
                    log(f"  {exc}")
            if not source:
                raise RuntimeError("Could not download an LCA disclosure file from dol.gov. Download one from "
                                   f"{PERFORMANCE_PAGE} and pass it with --lca.")
        log(f"Reading {source} (this can take several minutes)...")
        employers = rank_employers(read_lca_rows(path), title_patterns or DEFAULT_TITLE_PATTERNS)
        log(f"{len(employers)} employers filed H-1Bs for matching titles; checking the top {min(len(employers), max_employers)}.")
    with httpx.Client(timeout=20, headers={"User-Agent": "agenticjobsearch/0.4"}, follow_redirects=True) as client:
        found = match_boards(employers[:max_employers], client, log=log)
    out.write_text(to_toml(found, source), encoding="utf-8")
    log(f"Wrote {len(found)} companies to {out}.")
    return found


# --- Watchlist: companies you name yourself (for example from your JobPilot tracker) ---------------

def read_watchlist(path: Path) -> list[str]:
    """One company name per line; blank lines and lines starting with # are ignored."""
    names: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        name = line.split("#", 1)[0].strip()
        if name and name.lower() not in {n.lower() for n in names}:
            names.append(name)
    return names


def watchlist_toml(found: list[Found], missing: list[str], source: str) -> str:
    lines = [f"# Generated by `ajs watchlist` on {date.today().isoformat()} from {source}.",
             "# Companies you asked to watch, whose careers page answered on Greenhouse, Ashby or Lever.",
             "# Edit the names in the watchlist file, not this file.", ""]
    for f in sorted(found, key=lambda f: f.name.lower()):
        lines += ["[[companies]]", f"name = {_q(f.name)}", f"ats = {_q(f.ats)}", f"slug = {_q(f.slug)}", ""]
    if missing:
        lines += ["# Not found on Greenhouse, Ashby or Lever (Workday, own careers site, or a different board name).",
                  "# Add one by hand in search.example.toml if you know its board, e.g. job-boards.greenhouse.io/<slug>."]
        lines += [f"#   {m}" for m in sorted(missing, key=str.lower)]
    return "\n".join(lines) + "\n"


def watchlist(names_file: Path, out: Path, *, client: httpx.Client | None = None, workers: int = 8,
              log: Callable[[str], None] = lambda m: print(m, file=sys.stderr)) -> tuple[list[Found], list[str]]:
    """Find the job board for each named company and write a company file the search can read."""
    names = read_watchlist(names_file)
    own = client is None
    client = client or httpx.Client(timeout=20, headers={"User-Agent": "agenticjobsearch/0.4"}, follow_redirects=True)
    try:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(lambda n: probe(Employer(n, 0, 0), client), names))
    finally:
        if own:
            client.close()
    found, missing, seen = [], [], set()
    for name, f in zip(names, results):
        if f is None:
            missing.append(name)
        elif (f.ats, f.slug) not in seen:
            seen.add((f.ats, f.slug))
            found.append(f)
    out.write_text(watchlist_toml(found, missing, names_file.name), encoding="utf-8")
    log(f"Watchlist: {len(found)} of {len(names)} companies have a Greenhouse, Ashby or Lever board; wrote {out}.")
    return found, missing
