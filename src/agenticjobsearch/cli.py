"""Command-line entry point: `ajs search | score | outreach | run | check-companies | discover-companies | watchlist`."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from . import __version__, prompts, render, search, shortlist, tracker
from .claude import ClaudeError, ask
from .loaders import load_text
from .models import FitReport, Outreach, Triage

CHANNELS = ["linkedin-note", "linkedin-message", "email"]


def score(resume: str, job: str) -> FitReport:
    return ask(prompts.SCORE_SYSTEM, prompts.score_prompt(resume, job), FitReport, effort="medium")


def draft(resume: str, job: str, report: FitReport, channel: str, to: str, notes: str | None) -> Outreach:
    prompt = prompts.outreach_prompt(resume, job, report.model_dump_json(indent=2), channel, to, notes)
    return ask(prompts.OUTREACH_SYSTEM, prompt, Outreach, effort="low")


def _save(out_dir: Path | None, report: FitReport, text: str) -> None:
    if not out_dir:
        return
    out_dir.mkdir(parents=True, exist_ok=True)
    slug = "".join(c if c.isalnum() else "-" for c in f"{report.company}-{report.role}".lower()).strip("-")
    path = out_dir / f"{slug[:80]}.md"
    path.write_text(text, encoding="utf-8")
    print(f"\nSaved to {path}", file=sys.stderr)


def _log(args: argparse.Namespace, report: FitReport) -> None:
    row = tracker.to_row(report, args.job)
    if args.log_csv:
        tracker.log_csv(Path(args.log_csv), row)
        print(f"Logged to {args.log_csv}", file=sys.stderr)
    if args.log_sheet:
        url = tracker.log_sheet(row)
        print(f"Logged to Google Sheet: {url}", file=sys.stderr)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="ajs", description=__doc__)
    p.add_argument("--version", action="version", version=f"agenticjobsearch {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--resume", required=True, help="Resume as .pdf, .md or .txt")
        sp.add_argument("--job", required=True, help="Job description: file path, URL, or '-' for stdin")
        sp.add_argument("--out", type=Path, help="Directory to save a Markdown report")
        sp.add_argument("--log-csv", metavar="PATH", help="Append a row to a local CSV tracker")
        sp.add_argument("--log-sheet", action="store_true", help="Append a row to your Google Sheet tracker")

    common(sub.add_parser("score", help="Score fit between your resume and a job description"))
    for name, help_ in [("outreach", "Score, then draft one outreach message"),
                        ("run", "Score, draft outreach, and save everything")]:
        sp = sub.add_parser(name, help=help_)
        common(sp)
        sp.add_argument("--channel", choices=CHANNELS, default="linkedin-message")
        sp.add_argument("--to", default="the hiring manager", help="Who the message is for")
        sp.add_argument("--notes", help="Extra context, e.g. a referral or shared connection")
    sp = sub.add_parser("search", help="Find roles at your target companies and rank them by fit")
    sp.add_argument("--config", default="search.toml", help="Search settings and company list (TOML)")
    sp.add_argument("--resume", help="Resume for Security SE / FDE roles (.pdf, .md or .txt)")
    sp.add_argument("--resume-grc", help="Optional second resume for GRC / compliance roles")
    sp.add_argument("--dry-run", action="store_true", help="Fetch and filter only; no Claude calls")
    sp.add_argument("--state-dir", type=Path, default=Path(".ajs-state"),
                    help="Where the score cache, spend ledger and seen list live")
    sp.add_argument("--shortlist", action="store_true", help="Append new roles to the 'Daily Shortlist' sheet tab")
    sp.add_argument("--email", action="store_true", help="Email a digest of the new roles (SMTP)")
    sp.add_argument("--quiet", action="store_true", help="Print counts only, not job details (for public CI logs)")
    sp.add_argument("--log-csv", metavar="PATH", help="Write ranked roles to a CSV")
    sp.add_argument("--log-sheet", action="store_true", help="Append ranked roles to a 'Search results' sheet tab")
    sp = sub.add_parser("discover-companies",
                        help="Build a company list from public H-1B filings for roles like yours")
    sp.add_argument("--out", type=Path, default=Path("companies.discovered.toml"))
    sp.add_argument("--lca", help="LCA disclosure file (.xlsx/.csv) or URL; default: newest from dol.gov")
    sp.add_argument("--max-employers", type=int, default=600, help="How many top employers to check")
    sp = sub.add_parser("watchlist", help="Find the job boards for companies listed in a watchlist file")
    sp.add_argument("--names", type=Path, default=Path("watchlist.txt"), help="One company name per line")
    sp.add_argument("--out", type=Path, default=Path("companies.watchlist.toml"))
    sp = sub.add_parser("check-companies", help="Check that each company's job board can be reached")
    sp.add_argument("--config", default="search.toml")
    return p


def _search(args: argparse.Namespace) -> None:
    from .budget import Budget
    from .claude import ask_batch

    prefs, _ = search.load_config(args.config)
    resumes: dict[str, str] = {}
    if not args.dry_run:
        if not args.resume:
            raise ValueError("--resume is required unless you use --dry-run")
        resumes["security"] = load_text(args.resume)
        if args.resume_grc:
            resumes["grc"] = load_text(args.resume_grc)
    budget = Budget(args.state_dir / "spend.json", prefs.monthly_budget_usd)

    def triage_fn(job: str) -> Triage:
        return ask(prompts.TRIAGE_SYSTEM, prompts.triage_prompt(resumes, job), Triage, effort="low",
                   model=prefs.triage_model, max_tokens=4000, on_cost=budget.charge)

    def score_fn(items: dict[str, tuple[str, str]]) -> dict[str, FitReport]:
        reqs = {k: (prompts.SCORE_SYSTEM, prompts.score_prompt(resumes.get(track, resumes["security"]), job))
                for k, (track, job) in items.items()}
        if prefs.use_batch:
            return ask_batch(reqs, FitReport, effort="medium", model=prefs.score_model, on_cost=budget.charge)
        out = {}
        for k, (system, prompt) in reqs.items():
            try:
                out[k] = ask(system, prompt, FitReport, effort="medium", model=prefs.score_model,
                             on_cost=budget.charge)
            except ClaudeError as exc:
                print(f"warning: scoring failed for {k}: {exc}", file=sys.stderr)
        return out

    applied = None
    if os.environ.get("AJS_SHEET_ID") and os.environ.get("GOOGLE_APPLICATION_CREDENTIALS"):
        try:
            applied = tracker.load_applications(tab=prefs.tracker_tab)
        except Exception as exc:  # the search still runs without the cross-check
            print(f"warning: could not read your tracker: {exc}", file=sys.stderr)
    seen = shortlist.load_seen(args.state_dir)
    if args.shortlist and not args.dry_run:
        seen |= shortlist.sheet_links()
    rows = search.run_search(args.config, triage_fn=triage_fn, score_fn=score_fn, budget=budget,
                             state_dir=args.state_dir, dry_run=args.dry_run, exclude_urls=seen,
                             applied=applied)
    spend = (f"Claude cost this run: ${budget.run_spent:.2f}. This month: ${budget.spent:.2f} "
             f"of your ${budget.limit:.2f} cap.")
    print(f"{len(rows)} roles on today's shortlist." if args.quiet else search.table(rows))
    print(spend, file=sys.stderr)
    if args.dry_run:
        return
    sheet_url = None
    if args.shortlist:
        sheet_url = shortlist.write_sheet(rows)
        print(f"Added {len(rows)} roles to the '{shortlist.TAB}' tab.", file=sys.stderr)
    if args.email:
        to = shortlist.send_email(*shortlist.digest(rows, sheet_url, spend))
        print("Sent the email digest." if args.quiet else f"Sent the email digest to {to}.", file=sys.stderr)
    shortlist.save_seen(args.state_dir, seen | {r.job.url for r in rows})
    csv_rows = search.to_csv_rows(rows)
    if args.log_csv:
        tracker.log_csv_rows(Path(args.log_csv), csv_rows, search.SEARCH_HEADER)
        print(f"Wrote {len(rows)} roles to {args.log_csv}", file=sys.stderr)
    if args.log_sheet:
        url = tracker.log_sheet_rows(csv_rows, search.SEARCH_HEADER, tab="Search results")
        print(f"Logged to Google Sheet: {url}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.cmd == "check-companies":
            print("\n".join(search.check_companies(args.config)))
            return 0
        if args.cmd == "discover-companies":
            from .discover import discover
            discover(args.out, lca=args.lca, max_employers=args.max_employers)
            return 0
        if args.cmd == "watchlist":
            from .discover import watchlist
            watchlist(args.names, args.out)
            return 0
        if args.cmd == "search":
            _search(args)
            return 0
        resume, job = load_text(args.resume), load_text(args.job)
        report = score(resume, job)
        text = render.report_md(report)
        if args.cmd in ("outreach", "run"):
            text += "\n" + render.outreach_md(draft(resume, job, report, args.channel, args.to, args.notes), args.channel)
        print(text)
        if args.cmd == "run" and not args.out:
            args.out = Path("out")
        _save(args.out, report, text)
        _log(args, report)
    except (ClaudeError, FileNotFoundError, ValueError, RuntimeError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
