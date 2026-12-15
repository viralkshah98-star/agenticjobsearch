"""Plain-text and Markdown rendering for terminal output and saved reports."""

from __future__ import annotations

from .models import FitReport, Outreach

ICON = {"met": "[x]", "partial": "[~]", "missing": "[ ]"}


def report_md(r: FitReport) -> str:
    lines = [f"# {r.role} at {r.company}", "",
             f"**Fit score:** {r.score}/100 ({r.verdict})", "", r.summary, "",
             "## Requirements", ""]
    for req in r.requirements:
        ev = f": {req.evidence}" if req.evidence else ""
        lines.append(f"- {ICON[req.status]} {req.requirement}{ev}")
    lines += ["", "## Lead with", ""] + [f"- {t}" for t in r.talking_points]
    visa = r.sponsorship.replace("_", " ")
    lines += ["", f"**Visa sponsorship:** {visa}" + (f' ("{r.sponsorship_evidence}")' if r.sponsorship_evidence else "")]
    lines += ["", "## Gaps to address", ""] + [f"- {g}" for g in r.gaps or ["None flagged"]]
    return "\n".join(lines) + "\n"


def outreach_md(o: Outreach, channel: str) -> str:
    head = f"## {channel.title()} draft\n\n"
    subj = f"**Subject:** {o.subject}\n\n" if o.subject else ""
    return head + subj + o.message.strip() + "\n"
