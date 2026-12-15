"""`ajs search`: fetch roles, filter cheaply, score the best matches with Claude, rank."""

from __future__ import annotations

import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path

import httpx

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    import tomli as tomllib

from . import sponsorship
from .models import FitReport
from .sources import UA, Company, Job, fetch_company


@dataclass
class Prefs:
    titles: list[str]
    exclude_titles: list[str]
    locations: list[str]
    include_remote: bool
    needs_sponsorship: bool
    sponsor_history_csv: str | None
    max_to_score: int
    min_score: int


def load_config(path: str | Path) -> tuple[Prefs, list[Company]]:
    data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    s = data.get("search", {})
    prefs = Prefs(
        titles=s.get("titles", []),
        exclude_titles=s.get("exclude_titles", []),
        locations=s.get("locations", []),
        include_remote=s.get("include_remote", True),
        needs_sponsorship=s.get("needs_sponsorship", False),
        sponsor_history_csv=s.get("sponsor_history_csv"),
        max_to_score=s.get("max_to_score", 20),
        min_score=s.get("min_score", 0),
    )
    companies = [Company(c["name"], c["ats"].lower(), c["slug"]) for c in data.get("companies", [])]
    if not prefs.titles or not companies:
        raise ValueError(f"{path}: needs [search].titles and at least one [[companies]] entry")
    return prefs, companies


def _has(text: str, words: list[str]) -> bool:
    t = text.lower()
    return any(re.search(r"\b" + re.escape(w.lower()) + r"\b", t) for w in words)


def prefilter(jobs: list[Job], p: Prefs) -> list[Job]:
    """Keyword filter on title and location. No API calls."""
    keep = []
    for j in jobs:
        if not _has(j.title, p.titles) or _has(j.title, p.exclude_titles):
            continue
        if p.locations and not (_has(j.location, p.locations) or (p.include_remote and j.remote)):
            continue
        keep.append(j)
    return keep


def fetch_all(companies: list[Company]) -> tuple[list[Job], list[str]]:
    jobs, errors = [], []
    with httpx.Client(timeout=30, headers=UA, follow_redirects=True) as client:
        def one(c: Company):
            try:
                return fetch_company(c, client), None
            except Exception as exc:  # report and keep going
                return [], f"{c.name} ({c.ats}/{c.slug}): {exc}"
        with ThreadPoolExecutor(max_workers=8) as pool:
            for found, err in pool.map(one, companies):
                jobs += found
                if err:
                    errors.append(err)
    return jobs, errors


@dataclass
class Ranked:
    job: Job
    report: FitReport | None
    posting_signal: str
    h1b_history: int | None

    @property
    def rank_score(self) -> float:
        base = self.report.score if self.report else 0
        if self.h1b_history:  # small nudge for a proven sponsor
            base += 3
        return base


class Cache:
    """Scores are cached by job URL so re-running a search doesn't re-bill old postings."""

    def __init__(self, path: Path):
        self.path = path
        self.data = json.loads(path.read_text()) if path.exists() else {}

    def get(self, key: str) -> FitReport | None:
        return FitReport.model_validate(self.data[key]) if key in self.data else None

    def put(self, key: str, r: FitReport) -> None:
        self.data[key] = r.model_dump()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, indent=1))


def run_search(config: str, resume: str, scorer, cache_path: Path = Path(".ajs-cache.json"),
               dry_run: bool = False, log=lambda m: print(m, file=sys.stderr)) -> list[Ranked]:
    prefs, companies = load_config(config)
    jobs, errors = fetch_all(companies)
    for e in errors:
        log(f"warning: {e}")
    matched = prefilter(jobs, prefs)
    log(f"Fetched {len(jobs)} roles from {len(companies) - len(errors)} companies; "
        f"{len(matched)} match your titles and locations.")

    history = sponsorship.load_sponsor_history(prefs.sponsor_history_csv)
    ranked: list[Ranked] = []
    for j in matched:
        sig = sponsorship.posting_signal(j.description)
        if prefs.needs_sponsorship and sig == "not_offered":
            continue
        ranked.append(Ranked(j, None, sig, sponsorship.history_for(j.company, history)))
    if prefs.needs_sponsorship:
        log(f"{len(matched) - len(ranked)} dropped because the posting rules out visa sponsorship.")
    if dry_run:
        return ranked

    cache = Cache(cache_path)
    # Score cached ones for free, then new ones up to the budget, newest postings first.
    ranked.sort(key=lambda r: r.job.posted, reverse=True)
    new = 0
    for r in ranked:
        r.report = cache.get(r.job.id)
        if r.report is None and new < prefs.max_to_score:
            log(f"Scoring {r.job.company}: {r.job.title}")
            r.report = scorer(resume, f"{r.job.title}\n{r.job.company}\n{r.job.location}\n\n{r.job.description}")
            cache.put(r.job.id, r.report)
            new += 1
    skipped = sum(r.report is None for r in ranked)
    if skipped:
        log(f"{skipped} more matches not scored (max_to_score = {prefs.max_to_score}). Run again to continue.")
    out = [r for r in ranked if r.report and r.report.score >= prefs.min_score]
    if prefs.needs_sponsorship:
        out = [r for r in out if r.report.sponsorship != "not_offered"]
    return sorted(out, key=lambda r: r.rank_score, reverse=True)


def table(rows: list[Ranked]) -> str:
    lines = ["| # | Score | Company | Role | Location | Visa | Link |", "|---|---|---|---|---|---|---|"]
    for i, r in enumerate(rows, 1):
        visa = r.report.sponsorship.replace("_", " ") if r.report else r.posting_signal.replace("_", " ")
        if r.h1b_history:
            visa += f" (H-1B history: {r.h1b_history})"
        score = f"{r.report.score} {r.report.verdict}" if r.report else "-"
        lines.append(f"| {i} | {score} | {r.job.company} | {r.job.title} | {r.job.location} | {visa} | {r.job.url} |")
    return "\n".join(lines)


def to_csv_rows(rows: list[Ranked]) -> list[list[str]]:
    return [[r.job.posted, r.job.company, r.job.title, r.job.location, str(r.report.score if r.report else ""),
             r.report.verdict if r.report else "", r.report.sponsorship if r.report else r.posting_signal,
             str(r.h1b_history if r.h1b_history is not None else ""), r.job.url,
             r.report.summary if r.report else ""] for r in rows]


SEARCH_HEADER = ["Posted", "Company", "Role", "Location", "Score", "Verdict", "Sponsorship",
                 "H-1B history", "URL", "Summary"]


def check_companies(config: str) -> list[str]:
    _, companies = load_config(config)
    lines = []
    with httpx.Client(timeout=30, headers=UA, follow_redirects=True) as client:
        for c in companies:
            try:
                lines.append(f"ok    {c.name}: {len(fetch_company(c, client))} open roles")
            except Exception as exc:
                lines.append(f"FAIL  {c.name} ({c.ats}/{c.slug}): {exc}")
    return lines


__all__ = ["run_search", "table", "check_companies", "to_csv_rows", "SEARCH_HEADER", "asdict"]
