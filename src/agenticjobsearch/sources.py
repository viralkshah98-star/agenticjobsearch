"""Fetch open roles from public applicant-tracking-system (ATS) job board APIs.

Many companies host their careers page on Greenhouse, Lever or Ashby, and each of
those exposes a public, unauthenticated JSON feed of open roles. Using those feeds
avoids scraping job boards such as LinkedIn or Indeed, whose terms forbid it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

import httpx

from .loaders import html_to_text

UA = {"User-Agent": "agenticjobsearch/0.3"}


@dataclass
class Company:
    name: str
    ats: str  # greenhouse | lever | ashby
    slug: str
    h1b_filings: int | None = None  # from `ajs discover-companies`


@dataclass
class Job:
    company: str
    title: str
    location: str
    url: str
    description: str
    remote: bool = False
    posted: str = ""
    id: str = field(default="")

    def __post_init__(self) -> None:
        self.id = self.id or self.url


def _greenhouse(c: Company, client: httpx.Client) -> list[Job]:
    r = client.get(f"https://boards-api.greenhouse.io/v1/boards/{c.slug}/jobs", params={"content": "true"})
    r.raise_for_status()
    jobs = []
    for j in r.json().get("jobs", []):
        loc = (j.get("location") or {}).get("name", "")
        jobs.append(Job(c.name, j.get("title", ""), loc, j.get("absolute_url", ""),
                        html_to_text(html_to_text(j.get("content", ""))),  # content is HTML-escaped HTML
                        remote="remote" in loc.lower(),
                        posted=(j.get("first_published") or j.get("updated_at") or "")[:10]))
    return jobs


def _ms_date(ms) -> str:
    try:
        return datetime.fromtimestamp(int(ms) / 1000, tz=timezone.utc).date().isoformat()
    except (TypeError, ValueError):
        return ""


def _lever(c: Company, client: httpx.Client) -> list[Job]:
    r = client.get(f"https://api.lever.co/v0/postings/{c.slug}", params={"mode": "json"})
    r.raise_for_status()
    jobs = []
    for j in r.json():
        cats = j.get("categories") or {}
        lists = "\n".join(f"{x.get('text', '')}\n{html_to_text(x.get('content', ''))}" for x in j.get("lists", []))
        desc = "\n\n".join(filter(None, [j.get("descriptionPlain", ""), lists, j.get("additionalPlain", "")]))
        loc = cats.get("location", "") or ", ".join(cats.get("allLocations", []) or [])
        jobs.append(Job(c.name, j.get("text", ""), loc, j.get("hostedUrl", ""), desc,
                        remote=j.get("workplaceType") == "remote" or "remote" in loc.lower(),
                        posted=_ms_date(j.get("createdAt"))))
    return jobs


def _ashby(c: Company, client: httpx.Client) -> list[Job]:
    r = client.get(f"https://api.ashbyhq.com/posting-api/job-board/{c.slug}")
    r.raise_for_status()
    jobs = []
    for j in r.json().get("jobs", []):
        locs = [j.get("location", "")] + [s.get("location", "") for s in j.get("secondaryLocations") or []]
        loc = "; ".join(x for x in locs if x)
        jobs.append(Job(c.name, j.get("title", ""), loc, j.get("jobUrl", ""),
                        j.get("descriptionPlain") or html_to_text(j.get("descriptionHtml", "")),
                        remote=bool(j.get("isRemote")) or j.get("workplaceType") == "Remote",
                        posted=(j.get("publishedAt") or "")[:10]))
    return jobs


FETCHERS = {"greenhouse": _greenhouse, "lever": _lever, "ashby": _ashby}


def fetch_company(c: Company, client: httpx.Client | None = None) -> list[Job]:
    if c.ats not in FETCHERS:
        raise ValueError(f"{c.name}: unknown ats {c.ats!r} (use greenhouse, lever or ashby)")
    own = client is None
    client = client or httpx.Client(timeout=30, headers=UA, follow_redirects=True)
    try:
        return FETCHERS[c.ats](c, client)
    finally:
        if own:
            client.close()
