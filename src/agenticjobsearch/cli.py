"""Command-line entry point: `ajs search | score | outreach | run | check-companies`."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__, prompts, render, search, tracker
from .claude import ClaudeError, ask
from .loaders import load_text
from .models import FitReport, Outreach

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
    sp.add_argument("--resume", required=True, help="Resume as .pdf, .md or .txt")
    sp.add_argument("--dry-run", action="store_true", help="Fetch and filter only; no Claude calls")
    sp.add_argument("--log-csv", metavar="PATH", help="Write ranked roles to a CSV")
    sp.add_argument("--log-sheet", action="store_true", help="Append ranked roles to your Google Sheet")
    sp = sub.add_parser("check-companies", help="Check that each company's job board can be reached")
    sp.add_argument("--config", default="search.toml")
    return p


def _search(args: argparse.Namespace) -> None:
    resume = "" if args.dry_run else load_text(args.resume)
    rows = search.run_search(args.config, resume, score, dry_run=args.dry_run)
    print(search.table(rows))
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
    except (ClaudeError, FileNotFoundError, ValueError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
