"""Log scored jobs to a CSV file or a Google Sheet."""

from __future__ import annotations

import csv
import os
from datetime import date
from pathlib import Path

from .models import FitReport

HEADER = ["Date", "Company", "Role", "Score", "Verdict", "Source", "Status", "Summary"]


def to_row(report: FitReport, source: str, status: str = "Scored") -> list[str]:
    src = source if source.startswith("http") else Path(source).name
    return [date.today().isoformat(), report.company, report.role, str(report.score),
            report.verdict, src, status, report.summary]


def log_csv(path: Path, row: list[str], header: list[str] = HEADER) -> None:
    log_csv_rows(path, [row], header)


def log_csv_rows(path: Path, rows: list[list[str]], header: list[str] = HEADER) -> None:
    new = not path.exists()
    with path.open("a", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        if new:
            writer.writerow(header)
        writer.writerows(rows)


def log_sheet(row: list[str], sheet_id: str | None = None, tab: str | None = None) -> str:
    return log_sheet_rows([row], HEADER, sheet_id, tab)


def log_sheet_rows(rows: list[list[str]], header: list[str], sheet_id: str | None = None,
                   tab: str | None = None) -> str:
    """Append rows to a Google Sheet using a service account. Returns the sheet URL."""
    try:
        import gspread
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("Install the Sheets extra: pip install 'agenticjobsearch[sheets]'") from exc

    sheet_id = sheet_id or os.environ.get("AJS_SHEET_ID")
    tab = tab or os.environ.get("AJS_SHEET_TAB", "Applications")
    creds = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
    if not sheet_id or not creds:
        raise RuntimeError("Set AJS_SHEET_ID and GOOGLE_APPLICATION_CREDENTIALS to log to Sheets.")

    gc = gspread.service_account(filename=creds)
    sh = gc.open_by_key(sheet_id)
    try:
        ws = sh.worksheet(tab)
    except gspread.WorksheetNotFound:
        ws = sh.add_worksheet(title=tab, rows=1000, cols=len(header))
        ws.append_row(header)
    if rows:
        ws.append_rows(rows, value_input_option="USER_ENTERED")
    return sh.url


# --- Cross-checking against your application tracker -------------------------------------------

class AppliedIndex:
    """Roles and companies already in your tracker's Applications tab.

    A posting is skipped if its link is in the tracker, or if the same company already has a row
    with a similar title. Companies whose sponsorship answer is "Confirmed no" can be skipped
    entirely; "Confirmed yes" gives that company's roles a small ranking boost.
    """

    def __init__(self, rows: list[dict[str, str]]):
        from .discover import norm_name

        abbrev = {"sr": "senior", "jr": "junior", "mgr": "manager", "eng": "engineer"}
        self._norm = lambda x: " ".join(abbrev.get(w, w) for w in norm_name(x).split())
        self.links = {r.get("JD Link", "").strip().split("?")[0] for r in rows if r.get("JD Link", "").strip()}
        self.roles = [(norm_name(r.get("Company", "")), self._norm(r.get("Position", ""))) for r in rows
                      if r.get("Company", "").strip()]
        answer = lambda r: r.get("H1B Sponsorship", "").strip().lower()
        self.no_sponsor = {norm_name(r["Company"]) for r in rows if r.get("Company") and answer(r) == "confirmed no"}
        self.yes_sponsor = {norm_name(r["Company"]) for r in rows if r.get("Company") and answer(r) == "confirmed yes"}

    def _company_in(self, company: str, names) -> bool:
        from .discover import _similar
        return any(_similar(company, n) for n in names)

    def applied(self, company: str, title: str, url: str = "") -> bool:
        from difflib import SequenceMatcher
        if url and url.split("?")[0] in self.links:
            return True
        t = self._norm(title)
        for c, pos in self.roles:
            if pos and self._company_in(company, [c]) and (
                    t == pos or t in pos or pos in t or SequenceMatcher(None, t, pos).ratio() >= 0.85):
                return True
        return False

    def says_no(self, company: str) -> bool:
        return self._company_in(company, self.no_sponsor)

    def says_yes(self, company: str) -> bool:
        return self._company_in(company, self.yes_sponsor)


def load_applications(sheet_id: str | None = None, tab: str = "Applications") -> AppliedIndex:
    """Read the Applications tab of your tracker (needs the Sheets extra and a service account)."""
    import gspread

    sheet_id = sheet_id or os.environ.get("AJS_SHEET_ID")
    creds = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
    if not sheet_id or not creds:
        raise RuntimeError("Set AJS_SHEET_ID and GOOGLE_APPLICATION_CREDENTIALS to read your tracker.")
    values = gspread.service_account(filename=creds).open_by_key(sheet_id).worksheet(tab).get_all_values()
    header = [h.strip() for h in values[0]] if values else []
    return AppliedIndex([dict(zip(header, row)) for row in values[1:]])
