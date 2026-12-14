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


def log_csv(path: Path, row: list[str]) -> None:
    new = not path.exists()
    with path.open("a", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        if new:
            writer.writerow(HEADER)
        writer.writerow(row)


def log_sheet(row: list[str], sheet_id: str | None = None, tab: str | None = None) -> str:
    """Append a row to a Google Sheet using a service account. Returns the sheet URL."""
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
        ws = sh.add_worksheet(title=tab, rows=1000, cols=len(HEADER))
        ws.append_row(HEADER)
    ws.append_row(row, value_input_option="USER_ENTERED")
    return sh.url
