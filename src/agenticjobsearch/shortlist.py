"""Deliver the daily shortlist: a "Daily Shortlist" tab in Google Sheets and an email digest."""

from __future__ import annotations

import html
import json
import os
import smtplib
import ssl
from datetime import date
from email.message import EmailMessage
from pathlib import Path

from .search import Ranked, _visa

TAB = "Daily Shortlist"
HEADER = ["Date", "Company", "Position", "Location", "Link", "Fit Score", "Resume Track", "Sponsorship Signal",
          "Rationale", "Gaps", "Your Decision", "Skip Reason"]
TRACKS = {"security": "Security SE / FDE", "grc": "GRC / Compliance"}


def track_label(r: Ranked) -> str:
    label = TRACKS.get(r.track, r.track)
    if r.report and r.report.track_confidence < 0.7:
        label += " (please check)"
    return label


def to_rows(rows: list[Ranked], today: date | None = None) -> list[list[str]]:
    d = (today or date.today()).isoformat()
    return [[d, r.job.company, r.job.title, r.job.location, r.job.url,
             str(r.report.score) if r.report else "", track_label(r), _visa(r),
             r.report.summary if r.report else "", "; ".join(r.report.gaps) if r.report else "", "", ""]
            for r in rows]


# --- Seen list: roles already shortlisted on earlier days are not shown again ---------------

def load_seen(state_dir: Path) -> set[str]:
    p = state_dir / "shortlisted.json"
    return set(json.loads(p.read_text())) if p.exists() else set()


def save_seen(state_dir: Path, seen: set[str]) -> None:
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "shortlisted.json").write_text(json.dumps(sorted(seen), indent=0))


# --- Google Sheets ----------------------------------------------------------------------------

def _worksheet(sheet_id: str | None = None):
    try:
        import gspread
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("Install the Sheets extra: pip install 'agenticjobsearch[sheets]'") from exc
    sheet_id = sheet_id or os.environ.get("AJS_SHEET_ID")
    creds = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
    if not sheet_id or not creds:
        raise RuntimeError("Set AJS_SHEET_ID and GOOGLE_APPLICATION_CREDENTIALS to write the shortlist.")
    sh = gspread.service_account(filename=creds).open_by_key(sheet_id)
    try:
        ws = sh.worksheet(TAB)
    except gspread.WorksheetNotFound:
        ws = sh.add_worksheet(title=TAB, rows=1000, cols=len(HEADER))
        ws.append_row(HEADER)
    return sh, ws


# Other names a column may have in a tracker you set up yourself.
ALIASES = {"Link": ["JD Link", "URL"], "Position": ["Role", "Title"], "Location": ["Location & Work Mode"],
           "Sponsorship Signal": ["H1B Sponsorship", "Visa"], "Fit Score": ["Score"]}


def _col(header: list[str], name: str) -> int | None:
    """Index of a column by its name or one of its aliases (case-insensitive)."""
    lower = [h.strip().lower() for h in header]
    for n in [name] + ALIASES.get(name, []):
        if n.lower() in lower:
            return lower.index(n.lower())
    return None


def align(rows: list[list[str]], header: list[str]) -> tuple[list[str], list[list[str]]]:
    """Fit our rows to an existing header: matching columns by name, adding any that are missing."""
    header = list(header) or list(HEADER)
    for name in HEADER:
        if _col(header, name) is None:
            header.append(name)
    out = []
    for row in rows:
        cells = [""] * len(header)
        for name, value in zip(HEADER, row):
            cells[_col(header, name)] = value
        out.append(cells)
    return header, out


def sheet_links(sheet_id: str | None = None) -> set[str]:
    """Links already in the Daily Shortlist tab, so they are not added twice."""
    _, ws = _worksheet(sheet_id)
    values = ws.get_all_values()
    i = _col(values[0], "Link") if values else None
    return {r[i] for r in values[1:] if i is not None and len(r) > i and r[i]}


def write_sheet(rows: list[Ranked], sheet_id: str | None = None) -> str:
    sh, ws = _worksheet(sheet_id)
    if rows:
        current = ws.row_values(1)
        header, cells = align(to_rows(rows), current)
        if header != current:
            ws.update([header], "A1")
        ws.append_rows(cells, value_input_option="RAW", table_range="A1")
    return sh.url


# --- Email digest -----------------------------------------------------------------------------

def digest(rows: list[Ranked], sheet_url: str | None, spend_line: str) -> tuple[str, str, str]:
    """Return (subject, plain text, HTML) for the email digest."""
    today = date.today().strftime("%a %b %d")
    subject = f"Job shortlist for {today}: {len(rows)} new role{'s' if len(rows) != 1 else ''}"
    lines = [subject, ""]
    for i, r in enumerate(rows, 1):
        score = r.report.score if r.report else "-"
        lines += [f"{i}. {r.job.title} at {r.job.company} ({r.job.location})",
                  f"   Fit {score} | {track_label(r)} | Visa: {_visa(r)}",
                  f"   {r.report.summary if r.report else ''}", f"   {r.job.url}", ""]
    if not rows:
        lines.append("No new roles met your bar today.")
    if sheet_url:
        lines += ["", f"Mark Apply / Skip / Save in the sheet: {sheet_url}"]
    lines += ["", spend_line]
    text = "\n".join(lines)

    e = html.escape  # job text comes from third-party sites
    trs = "".join(
        f"<tr><td>{i}</td><td><b>{r.report.score if r.report else '-'}</b></td>"
        f"<td><a href=\"{e(r.job.url, quote=True)}\">{e(r.job.title)}</a><br>{e(r.job.company)} · {e(r.job.location)}"
        f"<br><small>{e(r.report.summary if r.report else '')}</small></td>"
        f"<td>{e(track_label(r))}</td><td>{e(_visa(r))}</td></tr>"
        for i, r in enumerate(rows, 1))
    body = (f"<table cellpadding='6' style='border-collapse:collapse;font-family:sans-serif;font-size:14px'>"
            f"<tr style='text-align:left'><th>#</th><th>Fit</th><th>Role</th><th>Resume</th><th>Visa</th></tr>{trs}</table>"
            if rows else "<p>No new roles met your bar today.</p>")
    link = f"<p><a href=\"{e(sheet_url, quote=True)}\">Mark Apply / Skip / Save in the sheet</a></p>" if sheet_url else ""
    page = (f"<html><body style='font-family:sans-serif'><h2>{e(subject)}</h2>{body}{link}"
            f"<p style='color:#666;font-size:12px'>{e(spend_line)}</p></body></html>")
    return subject, text, page


def send_email(subject: str, text: str, page: str) -> str:
    """Send through SMTP. Defaults suit Gmail with an app password."""
    user = os.environ.get("AJS_SMTP_USER")
    password = os.environ.get("AJS_SMTP_PASSWORD")
    to = os.environ.get("AJS_DIGEST_TO") or user
    if not user or not password:
        raise RuntimeError("Set AJS_SMTP_USER and AJS_SMTP_PASSWORD to send the email digest.")
    host = os.environ.get("AJS_SMTP_HOST", "smtp.gmail.com")
    port = int(os.environ.get("AJS_SMTP_PORT", "465"))
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = subject, user, to
    msg.set_content(text)
    msg.add_alternative(page, subtype="html")
    with smtplib.SMTP_SSL(host, port, context=ssl.create_default_context(), timeout=30) as s:
        s.login(user, password)
        s.send_message(msg)
    return to
