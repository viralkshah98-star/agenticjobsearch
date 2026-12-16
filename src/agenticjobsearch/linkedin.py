"""LinkedIn job-alert emails as a source, without scraping LinkedIn.

You set up saved job searches on LinkedIn, and LinkedIn emails you new matches from any
company. This module reads those emails from Gmail over IMAP (read-only, LinkedIn senders
only), pulls out each role's title, company and location, then looks for the same role on
the company's own careers page (Greenhouse, Ashby or Lever) to get the full description.
Roles it can't find there are kept with the LinkedIn link and no description.

It uses the same Gmail address and app password as the email digest
(AJS_SMTP_USER / AJS_SMTP_PASSWORD).
"""

from __future__ import annotations

import email
import imaplib
import os
import re
from dataclasses import dataclass
from datetime import date, timedelta
from email.message import Message
from typing import Callable

import httpx

from .discover import Employer, _similar, norm_name, probe
from .loaders import html_to_text
from .sources import Company, Job, fetch_company

SENDERS = ["jobalerts-noreply@linkedin.com", "jobs-noreply@linkedin.com", "jobs-listings@linkedin.com"]
JOB_URL = re.compile(r"https?://(?:www\.)?linkedin\.com/(?:comm/)?jobs/view/(\d+)")
# Badge lines LinkedIn puts between a role's location and its link.
NOISE = re.compile(r"^(view job|apply|easy apply|apply with resume( & profile)?|top applicant|actively (recruiting|hiring)|"
                   r"promoted( by hirer)?|reposted|new|fast growing|in your network|be an early applicant|"
                   r"\d+ (applicants?|connections?|company alums?|school alums?)|.*\balumni?\b.*|.*connections? work here.*|"
                   r"see all jobs.*|\$[\d,.]+k?.*|.*\bper (year|hour)\b.*|.*/(yr|year|hr)\b.*)$", re.IGNORECASE)


@dataclass
class Alert:
    title: str
    company: str
    location: str
    url: str


# --- Reading Gmail ---------------------------------------------------------------------------------

def fetch_alert_messages(lookback_days: int = 3, user: str | None = None, password: str | None = None,
                         host: str = "imap.gmail.com") -> list[Message]:
    user = user or os.environ.get("AJS_SMTP_USER")
    password = password or os.environ.get("AJS_SMTP_PASSWORD")
    if not user or not password:
        raise RuntimeError("Set AJS_SMTP_USER and AJS_SMTP_PASSWORD (Gmail app password) to read LinkedIn alerts.")
    since = (date.today() - timedelta(days=lookback_days)).strftime("%d-%b-%Y")
    out: list[Message] = []
    with imaplib.IMAP4_SSL(host) as imap:
        imap.login(user, password)
        imap.select('"[Gmail]/All Mail"', readonly=True)
        for sender in SENDERS:
            status, data = imap.search(None, "FROM", f'"{sender}"', "SINCE", since)
            if status != "OK":
                continue
            for num in data[0].split():
                status, parts = imap.fetch(num, "(BODY.PEEK[])")  # PEEK: don't mark as read
                if status == "OK" and parts and isinstance(parts[0], tuple):
                    out.append(email.message_from_bytes(parts[0][1]))
    return out


def message_text(msg: Message) -> tuple[str, bool]:
    """Return (text, details_below_link): the plain-text body, or the HTML body as text.

    In the plain-text version the role's details sit above its "View job" link; in the HTML
    version the link is the title and the details follow it.
    """
    plain, html = "", ""
    for part in msg.walk() if msg.is_multipart() else [msg]:
        ctype = part.get_content_type()
        if ctype not in ("text/plain", "text/html"):
            continue
        payload = part.get_payload(decode=True) or b""
        text = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
        if ctype == "text/plain" and not plain:
            plain = text
        elif ctype == "text/html" and not html:
            html = text
    if plain and JOB_URL.search(plain):
        return plain, False
    if html:
        # Put each link target on its own line, just before the link text.
        html = re.sub(r'<a\b[^>]*href="([^"]+)"[^>]*>', r"\n\1\n", html, flags=re.IGNORECASE)
        return html_to_text(html), True
    return plain, False


# --- Parsing ---------------------------------------------------------------------------------------

def parse_alerts(text: str, below: bool = False) -> list[Alert]:
    """Find each job link and take the title, company and location written next to it."""
    lines = [ln.strip() for ln in text.splitlines()]
    alerts: dict[str, Alert] = {}
    for i, line in enumerate(lines):
        m = JOB_URL.search(line)
        if not m:
            continue
        job_id = m.group(1)
        if job_id in alerts:
            continue
        above = []
        near = lines[i + 1:i + 9] if below else list(reversed(lines[max(0, i - 8):i]))
        for prev in near:
            if not prev or JOB_URL.search(prev) or prev.startswith("http") or set(prev) <= set("-–—_=·•|"):
                if above:
                    break
                continue
            prev = re.sub(r"^(view job:?)\s*", "", prev, flags=re.IGNORECASE).strip()
            if prev and not NOISE.match(prev):
                above.append(prev)
            if len(above) == 3:
                break
        if not below:
            above.reverse()
        if len(above) == 2 and "·" in above[1]:  # "Company · Location" on one line
            company, _, location = above[1].partition("·")
            above = [above[0], company.strip(), location.strip()]
        if len(above) >= 3:
            title, company, location = above[-3:]
        elif len(above) == 2:
            title, company, location = above[0], above[1], ""
        else:
            continue
        alerts[job_id] = Alert(title, company, location, f"https://www.linkedin.com/jobs/view/{job_id}/")
    return list(alerts.values())


# --- Matching to company career pages ------------------------------------------------------------

def _title_match(a: str, b: str) -> bool:
    a, b = norm_name(a), norm_name(b)
    return a == b or a in b or b in a


def resolve(alerts: list[Alert], companies: list[Company], client: httpx.Client,
            log: Callable[[str], None] = lambda m: None) -> list[Job]:
    """Turn alerts into Jobs, using the company's own posting when it can be found."""
    known = {norm_name(c.name): c for c in companies}
    boards: dict[str, list[Job] | None] = {}
    jobs: list[Job] = []
    found = 0
    for a in alerts:
        key = norm_name(a.company)
        if key not in boards:
            company = known.get(key) or next((c for k, c in known.items() if _similar(k, a.company)), None)
            if company is None:
                hit = probe(Employer(a.company, 0, 0), client)
                company = Company(a.company, hit.ats, hit.slug) if hit else None
            try:
                boards[key] = fetch_company(company, client) if company else None
            except (httpx.HTTPError, ValueError):
                boards[key] = None
        match = next((j for j in boards[key] or [] if _title_match(j.title, a.title)), None)
        if match:
            found += 1
            jobs.append(match)
        else:
            from .search import _generic_remote  # "United States" on LinkedIn usually means remote
            jobs.append(Job(a.company, a.title, a.location, a.url, "",
                            remote="remote" in a.location.lower() or _generic_remote(a.location),
                            posted=date.today().isoformat()))
    log(f"LinkedIn alerts: {len(alerts)} roles; {found} matched to the company's own careers page.")
    return jobs


def alert_jobs(companies: list[Company], client: httpx.Client, lookback_days: int = 3,
               log: Callable[[str], None] = lambda m: None) -> list[Job]:
    msgs = fetch_alert_messages(lookback_days)
    alerts = [a for m in msgs for a in parse_alerts(*message_text(m))]
    log(f"Read {len(msgs)} LinkedIn alert emails from the last {lookback_days} days.")
    return resolve(alerts, companies, client, log)
