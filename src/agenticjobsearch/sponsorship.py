"""H-1B / visa sponsorship signals.

Two independent signals:
1. What the posting says (regex over the description). Cheap, runs on every job.
2. Whether the company has filed H-1B petitions before, from an optional CSV you
   export from public data (e.g. the USCIS H-1B Employer Data Hub). See README.
Claude also reads the posting during scoring and reports what it found.
"""

from __future__ import annotations

import csv
import re
from pathlib import Path

NO_SPONSOR = [
    r"(unable|not able|cannot|can ?not|will not|won't|do(es)? not|don't)\s+(to\s+)?(provide\s+|offer\s+)?(visa\s+)?sponsor",
    r"(no|without)\s+(visa\s+|immigration\s+|employment\s+)?sponsorship",
    r"sponsorship\s+(is\s+)?(not\s+available|unavailable)",
    r"must\s+be\s+(a\s+)?(u\.?s\.?\s+citizen|authorized\s+to\s+work[^.]{0,60}without)",
    r"(active|current)\s+(security\s+)?clearance\s+(is\s+)?required",
    r"\bu\.?s\.?\s+citizenship\s+(is\s+)?required",
]
SPONSORS = [
    r"(visa|h-?1b|immigration)\s+sponsorship\s+(is\s+)?(available|provided|offered)",
    r"(we|will|can|able to)\s+(sponsor|provide sponsorship)",
    r"sponsorship\s+(may\s+be\s+)?(available|considered)",
]


def posting_signal(text: str) -> str:
    """Return 'not_offered', 'offered' or 'not_mentioned' based on the posting text."""
    t = text.lower()
    if any(re.search(p, t) for p in NO_SPONSOR):
        return "not_offered"
    if any(re.search(p, t) for p in SPONSORS):
        return "offered"
    return "not_mentioned"


def _norm(name: str) -> str:
    name = re.sub(r"[^a-z0-9 ]", "", name.lower())
    return re.sub(r"\b(inc|llc|corp|corporation|co|ltd|pbc|technologies|labs)\b", "", name).strip()


def load_sponsor_history(path: str | Path | None) -> dict[str, int]:
    """Read a CSV with an employer column and an optional approvals column."""
    if not path:
        return {}
    out: dict[str, int] = {}
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        cols = {c.lower(): c for c in reader.fieldnames or []}
        emp = next((cols[c] for c in cols if "employer" in c or c in ("company", "name")), None)
        appr = next((cols[c] for c in cols if "approval" in c or c in ("count", "filings")), None)
        if not emp:
            raise ValueError(f"{path}: needs an 'employer' or 'company' column")
        for row in reader:
            n = re.sub(r"[^0-9]", "", row.get(appr, "") or "") if appr else "1"
            out[_norm(row[emp])] = out.get(_norm(row[emp]), 0) + int(n or 0)
    return out


def history_for(company: str, history: dict[str, int]) -> int | None:
    """H-1B approvals on file for a company, or None if no history file was given."""
    if not history:
        return None
    key = _norm(company)
    return history.get(key, 0) or next((v for k, v in history.items() if k.startswith(key + " ")), 0)
