"""`ajs search`: fetch roles, filter for free, triage cheaply, score the best with Claude, rank.

Cost control, in order:
1. Free filters: title, location, domain keywords, freshness, visa sponsorship, dedup, and
   roles you have already seen. Most postings stop here.
2. Triage: a small, cheap model (Claude Haiku) takes a quick look at each survivor.
3. Full scoring: only the top `max_to_score` triaged roles get a full review, through the
   Batch API at half price. Every result is cached, so a role is never paid for twice.
4. A monthly budget cap is checked before every call.
"""

from __future__ import annotations

import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Callable

import httpx

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    import tomli as tomllib

from . import sponsorship
from .budget import Budget
from .models import FitReport, Triage
from .sources import UA, Company, Job, fetch_company

# Rough per-call costs used to decide whether the next call fits under the budget.
EST_TRIAGE_USD = 0.003
EST_SCORE_USD = 0.05

DEFAULT_DOMAIN_KEYWORDS = [
    "security", "cybersecurity", "AI", "artificial intelligence", "machine learning", "LLM", "LLMs",
    "generative AI", "GRC", "governance", "compliance", "risk", "SOC 2", "ISO 27001", "FedRAMP",
    "identity", "zero trust", "threat", "privacy",
]


@dataclass
class Prefs:
    titles: list[str]
    exclude_titles: list[str] = field(default_factory=list)
    locations: list[str] = field(default_factory=list)
    include_remote: bool = True
    domain_keywords: list[str] = field(default_factory=lambda: list(DEFAULT_DOMAIN_KEYWORDS))
    max_age_days: int = 30
    needs_sponsorship: bool = False
    sponsor_history_csv: str | None = None
    max_to_triage: int = 60
    min_triage_score: int = 50
    max_to_score: int = 10
    min_score: int = 60
    shortlist_size: int = 20
    monthly_budget_usd: float = 15.0
    triage_model: str = "claude-haiku-5-5"
    score_model: str = "claude-opus-5-5"
    use_batch: bool = True
    company_files: list[str] = field(default_factory=list)
    linkedin_alerts: bool = False
    tracker_tab: str = "Applications"
    skip_confirmed_no_sponsor: bool = True
    linkedin_lookback_days: int = 3


def load_config(path: str | Path) -> tuple[Prefs, list[Company]]:
    data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    s = dict(data.get("search", {}))
    known = Prefs.__dataclass_fields__
    unknown = sorted(set(s) - set(known))
    if unknown:
        raise ValueError(f"{path}: unknown [search] settings: {', '.join(unknown)}")
    prefs = Prefs(**s) if "titles" in s else None
    companies = _companies(data.get("companies", []))
    for extra in (prefs.company_files if prefs else []):
        f = Path(path).parent / extra
        if f.exists():
            companies += _companies(tomllib.loads(f.read_text(encoding="utf-8")).get("companies", []))
        else:
            print(f"warning: company file {f} not found; run `ajs discover-companies`", file=sys.stderr)
    seen: set[tuple[str, str]] = set()
    companies = [c for c in companies if (c.ats, c.slug.lower()) not in seen and not seen.add((c.ats, c.slug.lower()))]
    if not prefs or not prefs.titles or not companies:
        raise ValueError(f"{path}: needs [search].titles and at least one [[companies]] entry")
    return prefs, companies


def _companies(entries: list[dict]) -> list[Company]:
    return [Company(c["name"], c["ats"].lower(), c["slug"], c.get("h1b_filings")) for c in entries]


def _has(text: str, words: list[str]) -> bool:
    return any(re.search(r"(?<![\w-])" + re.escape(w) + r"(?![\w-])", text, re.IGNORECASE) for w in words)


def _fresh(posted: str, max_age_days: int, today: date | None = None) -> bool:
    if not posted or not max_age_days:
        return True  # unknown dates are kept
    try:
        return date.fromisoformat(posted[:10]) >= (today or date.today()) - timedelta(days=max_age_days)
    except ValueError:
        return True


_GENERIC_REMOTE = re.compile(
    r"\b(remote|anywhere|hybrid|usa|u\.?s\.?a?\.?|united states( of america)?|north america|americas|"
    r"east( coast)?|eastern|et|est|nationwide|work from home|wfh|flexible)\b", re.IGNORECASE)


def _generic_remote(location: str) -> bool:
    """True if any part of a remote location is open US-wide (or US East), not tied to other states."""
    for part in re.split(r"[;|/]|\bor\b", location or "") or [""]:
        if not re.sub(r"[\W_]+", "", _GENERIC_REMOTE.sub(" ", part)):
            return True
    return False


US_STATES = [
    "Alabama", "Alaska", "Arizona", "Arkansas", "California", "Colorado", "Connecticut", "Delaware", "Florida",
    "Georgia", "Hawaii", "Idaho", "Illinois", "Indiana", "Iowa", "Kansas", "Kentucky", "Louisiana", "Maine",
    "Maryland", "Massachusetts", "Michigan", "Minnesota", "Mississippi", "Missouri", "Montana", "Nebraska",
    "Nevada", "New Hampshire", "New Mexico", "North Carolina", "North Dakota", "Ohio", "Oklahoma", "Oregon",
    "Pennsylvania", "Rhode Island", "South Carolina", "South Dakota", "Tennessee", "Texas", "Utah", "Vermont",
    "Virginia", "Washington", "West Virginia", "Wisconsin", "Wyoming",
]


def _location_ok(j: Job, p: Prefs) -> bool:
    if _has(j.location, p.locations):
        return True
    if not (p.include_remote and j.remote):
        return False
    # A remote role limited to named states that aren't yours ("Illinois, USA, Remote; Texas, USA,
    # Remote") is dropped. A remote role tagged with an office city ("San Francisco") is kept.
    return _generic_remote(j.location) or not _has(j.location, US_STATES)


def prefilter(jobs: list[Job], p: Prefs, today: date | None = None) -> list[Job]:
    """Free filters on title, location, domain and freshness. No API calls."""
    keep = []
    for j in jobs:
        if not _has(j.title, p.titles) or _has(j.title, p.exclude_titles):
            continue
        if p.locations and not _location_ok(j, p):
            continue
        # Roles known only from a LinkedIn alert have no description; triage judges those.
        if p.domain_keywords and j.description and not _has(f"{j.title}\n{j.description}", p.domain_keywords):
            continue
        if not _fresh(j.posted, p.max_age_days, today):
            continue
        keep.append(j)
    return keep


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def dedup(jobs: list[Job]) -> list[Job]:
    """Drop repeats of the same company + title + location (e.g. one role posted twice)."""
    seen, out = set(), []
    for j in jobs:
        key = (_norm(j.company), _norm(j.title), _norm(j.location))
        if key not in seen:
            seen.add(key)
            out.append(j)
    return out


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
    triage: Triage | None = None
    boost: int = 0

    @property
    def track(self) -> str:
        if self.report:
            return self.report.resume_track
        return self.triage.resume_track if self.triage else "security"

    @property
    def rank_score(self) -> float:
        base = self.report.score if self.report else (self.triage.score if self.triage else 0)
        if self.h1b_history:  # small nudge for a proven sponsor
            base += 3
        return base + self.boost


class Cache:
    """Triage and scores are cached by job URL, so re-running never re-bills old postings."""

    def __init__(self, path: Path):
        self.path = Path(path)
        raw = json.loads(self.path.read_text()) if self.path.exists() else {}
        if raw and not {"triage", "score"} & set(raw):  # v0.2 cache: {url: FitReport}
            raw = {"score": raw}
        self.data = {"triage": raw.get("triage", {}), "score": raw.get("score", {})}

    def get(self, kind: str, key: str, model: type):
        v = self.data[kind].get(key)
        return model.model_validate(v) if v is not None else None

    def put(self, kind: str, key: str, value) -> None:
        self.data[kind][key] = value.model_dump()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, indent=1))


def job_text(j: Job) -> str:
    return f"{j.title}\n{j.company}\n{j.location}\n\n{j.description}"


def run_search(config: str, *, triage_fn: Callable[[str], Triage] | None,
               score_fn: Callable[[dict[str, tuple[str, str]]], dict[str, FitReport]] | None,
               budget: Budget | None = None, state_dir: Path = Path(".ajs-state"), dry_run: bool = False,
               exclude_urls: set[str] = frozenset(), applied=None,
               log: Callable[[str], None] = lambda m: print(m, file=sys.stderr)) -> list[Ranked]:
    """Run the whole pipeline and return ranked roles, best first.

    triage_fn(job_text) returns a Triage. score_fn({job_id: (resume_track, job_text)}) returns
    FitReports by job id. Both are expected to charge `budget` with their real cost.
    """
    prefs, companies = load_config(config)
    jobs, errors = fetch_all(companies)
    for e in errors:
        log(f"warning: {e}")
    if prefs.linkedin_alerts:
        from . import linkedin
        try:
            with httpx.Client(timeout=30, headers=UA, follow_redirects=True) as client:
                jobs += linkedin.alert_jobs(companies, client, prefs.linkedin_lookback_days, log)
        except Exception as exc:  # never let the alert source break the daily run
            log(f"warning: LinkedIn alerts skipped: {exc}")
    matched = dedup(prefilter(jobs, prefs))
    fresh = [j for j in matched if j.url not in exclude_urls and j.id not in exclude_urls]
    log(f"Fetched {len(jobs)} roles from {len(companies) - len(errors)} companies; {len(matched)} pass the "
        f"title, location, domain and freshness filters; {len(matched) - len(fresh)} of those were already shortlisted.")

    if applied is not None:
        before = len(fresh)
        fresh = [j for j in fresh if not applied.applied(j.company, j.title, j.url)]
        n_applied = before - len(fresh)
        if prefs.skip_confirmed_no_sponsor:
            fresh = [j for j in fresh if not applied.says_no(j.company)]
        log(f"Tracker: skipped {n_applied} roles you already have in it and {before - n_applied - len(fresh)} at "
            "companies that told you they can't sponsor.")

    history = sponsorship.load_sponsor_history(prefs.sponsor_history_csv)
    filings = {c.name: c.h1b_filings for c in companies if c.h1b_filings}
    ranked: list[Ranked] = []
    for j in fresh:
        sig = sponsorship.posting_signal(j.description)
        if prefs.needs_sponsorship and sig == "not_offered":
            continue
        ranked.append(Ranked(j, None, sig, sponsorship.history_for(j.company, history) or filings.get(j.company),
                             boost=5 if applied is not None and applied.says_yes(j.company) else 0))
    if prefs.needs_sponsorship:
        log(f"{len(fresh) - len(ranked)} dropped because the posting rules out visa sponsorship.")
    if dry_run or not ranked:
        return ranked

    cache = Cache(state_dir / "cache.json")
    ranked.sort(key=lambda r: r.job.posted, reverse=True)  # newest first when the budget runs short

    # Stage 1: cheap triage.
    todo = []
    for r in ranked:
        r.triage = cache.get("triage", r.job.id, Triage)
        r.report = cache.get("score", r.job.id, FitReport)
        if r.triage is None and r.report is None:
            todo.append(r)
    todo = todo[:prefs.max_to_triage]
    if budget:
        fits = int(budget.remaining // EST_TRIAGE_USD)
        if fits < len(todo):
            log(f"Monthly budget allows {fits} more triage calls; skipping {len(todo) - fits}.")
            todo = todo[:fits]
    if todo and triage_fn:
        log(f"Triaging {len(todo)} new roles with {prefs.triage_model}.")

        def one(r: Ranked):
            try:
                return r, triage_fn(job_text(r.job))
            except Exception as exc:  # keep going; the role is simply not triaged this run
                log(f"warning: triage failed for {r.job.company} {r.job.title}: {exc}")
                return r, None
        with ThreadPoolExecutor(max_workers=4) as pool:
            for r, t in pool.map(one, todo):
                if t:
                    r.triage = t
                    cache.put("triage", r.job.id, t)

    # Stage 2: full scoring for the best triaged roles only.
    candidates = [r for r in ranked if r.report is None and r.triage
                  and r.triage.relevant and r.triage.score >= prefs.min_triage_score]
    candidates.sort(key=lambda r: r.triage.score, reverse=True)
    n = prefs.max_to_score
    if budget:
        n = min(n, int(budget.remaining // EST_SCORE_USD))
    if len(candidates) > n:
        log(f"Fully scoring the top {n} of {len(candidates)} promising roles; the rest wait for the next run.")
    to_score = candidates[:max(n, 0)]
    if to_score and score_fn:
        log(f"Fully scoring {len(to_score)} roles with {prefs.score_model}.")
        reports = score_fn({r.job.id: (r.triage.resume_track, job_text(r.job)) for r in to_score})
        for r in to_score:
            if r.job.id in reports:
                r.report = reports[r.job.id]
                cache.put("score", r.job.id, r.report)

    out = [r for r in ranked if r.report and r.report.score >= prefs.min_score]
    if prefs.needs_sponsorship:
        out = [r for r in out if r.report.sponsorship != "not_offered"]
    return sorted(out, key=lambda r: r.rank_score, reverse=True)[:prefs.shortlist_size]


def _visa(r: Ranked) -> str:
    visa = (r.report.sponsorship if r.report else r.posting_signal).replace("_", " ")
    if r.h1b_history:
        visa += f" (H-1B history: {r.h1b_history})"
    return visa


def table(rows: list[Ranked]) -> str:
    lines = ["| # | Score | Track | Company | Role | Location | Visa | Link |", "|---|---|---|---|---|---|---|---|"]
    for i, r in enumerate(rows, 1):
        score = f"{r.report.score} {r.report.verdict}" if r.report else "-"
        lines.append(f"| {i} | {score} | {r.track} | {r.job.company} | {r.job.title} | {r.job.location} "
                     f"| {_visa(r)} | {r.job.url} |")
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


__all__ = ["run_search", "table", "check_companies", "to_csv_rows", "SEARCH_HEADER"]
