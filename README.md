# agenticjobsearch

[![CI](https://github.com/viralkshah98-star/agenticjobsearch/actions/workflows/ci.yml/badge.svg)](https://github.com/viralkshah98-star/agenticjobsearch/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.10%2B-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

A small command-line tool that uses Claude to do the most repetitive parts of a job search:

1. **Find and rank roles.** Pull open roles from your target companies' career pages, filter by title, location and visa sponsorship, then rank them by how well they fit your resume.
2. **Score fit.** Compare your resume with a job description, requirement by requirement, and get an honest 0 to 100 score with the evidence behind it.
3. **Draft outreach.** Write a short LinkedIn note, LinkedIn message, or email to a hiring manager that leads with your most relevant experience.

It can also log each scored role to a local CSV or a Google Sheet, so your tracker stays current without copy-and-paste.

> **What it does not do:** it doesn't apply to jobs, send messages, or scrape LinkedIn or Indeed (their terms forbid it). Search reads the public job feeds that Greenhouse, Lever and Ashby publish for each company's careers page. Every draft is for you to review and send yourself.

## Example

```console
$ ajs run --resume examples/sample_resume.md --job examples/sample_job.txt --channel linkedin-message

# Forward Deployed Engineer at Example AI Co.

**Fit score:** 81/100 (good)

Strong customer-facing technical background with hands-on LLM agent work.
Kubernetes is the main gap, and it is listed as nice to have.

## Requirements

- [x] 4+ years in a customer-facing technical role: Senior SE since 2022, plus analyst work
- [x] Strong Python and REST APIs: debugged API issues during customer PoCs
- [x] Experience building with LLMs: built an internal agent that drafts CRM notes
- [ ] Kubernetes

## Linkedin-Message draft

Hi Sam, I saw the Forward Deployed Engineer opening ...

Saved to out/example-ai-co--forward-deployed-engineer.md
```

*(Output shortened. Your scores and wording will differ from run to run.)*

## How it works

### Search and rank

```mermaid
flowchart LR
    C[search.toml<br/>titles, locations,<br/>visa needs, budget] --> F
    F["Fetch open roles<br/>Greenhouse / Lever / Ashby<br/>public JSON feeds"] --> P["Free filters<br/>title, location, domain,<br/>freshness, dedup, seen"]
    P --> V["Sponsorship check (free)<br/>posting text + optional<br/>H-1B history CSV"]
    V --> T["Triage (cheap)<br/>Claude Haiku<br/>~$0.001 per role"]
    T --> S["Full score (top 10)<br/>Claude Opus, Batch API<br/>~$0.03 per role"]
    S --> RK[Rank + pick resume track]
    RK --> OUT["Daily Shortlist tab<br/>+ email digest"]
```

**What it costs.** You pay only for roles that pass the free filters, and never twice for the same role, because triage and scores are cached by posting URL. A cheap model triages every survivor; only the best `max_to_score` (default 10) get a full review, sent through the Batch API at half price. A monthly cap (`monthly_budget_usd`, default $15) is checked before every call, and each run reports what it spent. Expect roughly $5 to $12 a month for a daily run. Set a spend limit in the [Anthropic Console](https://console.anthropic.com) as a backstop.

### Score and outreach for one role

```mermaid
flowchart LR
    R[Resume<br/>PDF / MD / TXT] --> L[Loaders<br/>text extraction]
    J[Job description<br/>file / URL / stdin] --> L
    L --> S["Score step<br/>Claude + structured output<br/>(FitReport)"]
    S --> O["Outreach step<br/>Claude + structured output<br/>(Outreach)"]
    S --> MD[Markdown report<br/>out/*.md]
    O --> MD
    S --> T{Tracker}
    T -->|--log-csv| CSV[(Local CSV)]
    T -->|--log-sheet| GS[(Google Sheet)]
```

Design choices:

- **Two focused calls, not an open-ended agent.** Scoring and drafting are well-defined steps, so the code controls the flow. That keeps runs fast, cheap, and predictable.
- **Structured outputs.** Each call returns JSON validated against a Pydantic schema (`FitReport`, `Outreach`), so the tool never parses free text and the tracker always gets clean fields.
- **Grounded prompts.** The prompts tell Claude to cite only evidence that is actually in the resume and to flag gaps instead of hiding them. See [`prompts.py`](src/agenticjobsearch/prompts.py).
- **Refusal fallback.** Requests opt into the API's server-side fallback so a rare safety decline is retried on a fallback model instead of failing.

| File | Purpose |
|---|---|
| `cli.py` | Commands: `search`, `check-companies`, `score`, `outreach`, `run` |
| `search.py` | Config, free filters, triage, scoring, cache, ranking |
| `budget.py` | Monthly spending cap |
| `discover.py` | Company list from public H-1B filings |
| `linkedin.py` | LinkedIn job-alert emails as a source |
| `shortlist.py` | Daily Shortlist sheet tab and email digest |
| `sources.py` | Greenhouse, Lever and Ashby job feed readers |
| `sponsorship.py` | Visa sponsorship signals from postings and H-1B history |
| `claude.py` | One wrapper around the Anthropic SDK, including batches and cost |
| `prompts.py` | All prompts, in one place |
| `models.py` | Pydantic schemas for Claude's output |
| `loaders.py` | PDF, text, URL and stdin input |
| `tracker.py` | CSV and Google Sheets logging |

## Setup

Requires Python 3.10 or newer.

```bash
git clone https://github.com/viralkshah98-star/agenticjobsearch.git
cd agenticjobsearch
python -m venv .venv && source .venv/bin/activate
pip install -e .            # add [sheets] for Google Sheets logging
```

Authenticate with Claude, using either option:

```bash
ant auth login                       # browser sign-in with a Claude Console account
export ANTHROPIC_API_KEY=sk-ant-...  # or an API key from console.anthropic.com
```

The default model is `claude-opus-5-5`. Set `AJS_MODEL` to use another one.

## Usage

### Find and rank roles

```bash
cp search.example.toml search.toml   # edit titles, locations, companies
ajs check-companies                  # confirm each company's job feed answers
ajs search --dry-run                 # free: fetch + filter, no Claude calls
ajs search --resume resume.pdf --resume-grc resume_grc.pdf --log-csv ranked.csv
```

Example output:

```text
| # | Score | Track | Company | Role | Location | Visa | Link |
|---|---|---|---|---|---|---|---|
| 1 | 88 strong | security | ExampleCo | Forward Deployed Engineer | New York, NY | not mentioned (H-1B history: 140) | https://... |
| 2 | 79 good | grc | Acme AI | GRC Lead | Remote (US) | offered | https://... |
```

To add a company, open its careers page and look at the job links. `job-boards.greenhouse.io/acme` means `ats = "greenhouse"`, `slug = "acme"`; `jobs.lever.co/acme` is Lever; `jobs.ashbyhq.com/acme` is Ashby. Companies on Workday or their own systems aren't supported yet.

**Grow the company list from H-1B filings.** `ajs discover-companies` downloads the Department of Labor's public [LCA disclosure data](https://www.dol.gov/agencies/eta/foreign-labor/performance) (every H-1B Labor Condition Application), keeps certified filings for Solutions Engineer, Sales Engineer, Forward Deployed, pre-sales and GRC titles, ranks employers by those filings (New York and New Jersey worksites first), and checks which ones have a Greenhouse, Ashby or Lever careers page. The result goes to `companies.discovered.toml`, which the search reads through `company_files`. Every company in it has recently sponsored H-1Bs for a role like yours, and its filing count is shown next to each role. The **Discover companies** GitHub Action refreshes the file on the 3rd of each month, and you can run it any time from the Actions tab. To run it locally: `pip install -e ".[discover]"`, then `ajs discover-companies`.

**Watch the companies you care about.** List company names in `watchlist.txt`, one per line (JobPilot keeps it in step with your tracker's active applications and your dream companies). `ajs watchlist` finds each company's Greenhouse, Ashby or Lever board and writes `companies.watchlist.toml`, which the daily search reads through `company_files`. Companies it can't find (Workday, their own careers site) are listed at the bottom of that file so you can add them by hand. The **Watchlist** GitHub Action reruns whenever `watchlist.txt` changes and every Monday.

**LinkedIn job alerts, without scraping.** Set up saved job searches on LinkedIn with daily email alerts (for example "Solutions Engineer" or "GRC Manager" in New York). With `linkedin_alerts = true`, each run reads those alert emails from Gmail over IMAP. The read is read-only, searches LinkedIn senders only, and leaves the mail unread. For each role, the run finds the same posting on the company's own Greenhouse, Ashby or Lever page, then filters and scores it like any other role. Roles it can't find there, for example at Workday companies, are kept with the LinkedIn link and judged on the title alone. This uses the same Gmail address and app password as the email digest.

**Visa sponsorship.** With `needs_sponsorship = true`, roles whose posting says "unable to sponsor", "without sponsorship", "US citizens only" or requires a clearance are dropped, both by a free text check and by Claude when it scores. Most postings say nothing either way, so for a stronger signal, download employer data from the [USCIS H-1B Employer Data Hub](https://www.uscis.gov/tools/reports-and-studies/h-1b-employer-data-hub) as CSV and set `sponsor_history_csv`. Companies with past approvals get a small ranking boost and the count is shown next to each role. A posting's silence is not a promise, so confirm with the recruiter.

### One role at a time

```bash
# Score only
ajs score --resume ~/Documents/resume.pdf --job job.txt

# Score from a posting URL and draft an email
ajs outreach --resume resume.pdf --job https://example.com/jobs/123 \
  --channel email --to "Jordan, Head of Solutions Engineering"

# Score, draft, save a report to ./out, and log to a CSV
ajs run --resume resume.pdf --job job.txt --log-csv applications.csv

# Paste a job description from the clipboard (macOS)
pbpaste | ajs score --resume resume.pdf --job -
```

| Option | Description |
|---|---|
| `--resume` | Your resume as `.pdf`, `.md`, or `.txt` |
| `--job` | Job description file, URL, or `-` for stdin |
| `--channel` | `linkedin-note` (under 300 characters), `linkedin-message`, or `email` |
| `--to` | Who the message is for |
| `--notes` | Extra context, such as a referral or shared connection |
| `--out` | Folder for the Markdown report (`run` defaults to `./out`) |
| `--log-csv` | Append a row to a CSV file |
| `--log-sheet` | Append a row to a Google Sheet |

### Google Sheets logging (optional)

1. Create a Google Cloud service account, enable the Google Sheets API, and download its JSON key. Keep the key outside this repo.
2. Share your tracker sheet with the service account's email address (Editor).
3. Set the environment variables:

```bash
pip install -e ".[sheets]"
export GOOGLE_APPLICATION_CREDENTIALS=/path/to/service_account.json
export AJS_SHEET_ID=<the long id in your sheet's URL>
export AJS_SHEET_TAB=Applications    # created with headers if missing
ajs run --resume resume.pdf --job job.txt --log-sheet
```

`run` appends `Date, Company, Role, Score, Verdict, Source, Status, Summary` to `AJS_SHEET_TAB`. `search --log-sheet` appends ranked roles to a tab named `Search results`.

## Daily run with GitHub Actions

[`.github/workflows/daily-search.yml`](.github/workflows/daily-search.yml) runs the search every weekday at 6:30 AM New York time (7:30 AM during daylight time). It adds new roles to a **Daily Shortlist** tab in your Google Sheet, with columns for your Apply / Skip / Save decision, and emails you a digest. A role is shown only once, so each day's list holds only new roles.

One-time setup, in your repo's **Settings → Secrets and variables → Actions**:

| Name | Type | What to put in it |
|---|---|---|
| `ANTHROPIC_API_KEY` | Secret | An API key from [console.anthropic.com](https://console.anthropic.com) |
| `RESUME_SECURITY` | Secret | Your Security SE / FDE resume as plain text |
| `RESUME_GRC` | Secret | Optional: your GRC resume as plain text |
| `GOOGLE_SERVICE_ACCOUNT_JSON` | Secret | The whole JSON key of a Google service account (see [Google Sheets logging](#google-sheets-logging-optional)) |
| `AJS_SHEET_ID` | Variable | The long id in your tracker sheet's URL. Share the sheet with the service account's email as Editor |
| `AJS_SMTP_USER` | Secret | The Gmail address that sends the digest |
| `AJS_SMTP_PASSWORD` | Secret | A Gmail [app password](https://myaccount.google.com/apppasswords) (needs 2-Step Verification), not your normal password |
| `AJS_DIGEST_TO` | Secret | Optional: where to send the digest (defaults to `AJS_SMTP_USER`) |
| `AJS_CONFIG` | Variable | Optional: another config file in the repo (defaults to `search.example.toml`) |

Then open **Actions → Daily job search → Run workflow**. Tick *dry run* first to check the job feeds for free, then run it for real. Skip the sheet or email secrets and that step is skipped.

With the Google Sheet connected, each run also reads your **Applications** tab. It skips roles you already track (same link, or the same company with a similar title) and companies whose *H1B Sponsorship* column says "Confirmed no". The Daily Shortlist rows are written under your tab's own column names; any missing column is added at the end.

Notes:

- Logs of a public repo are public, so the workflow runs with `--quiet` and logs counts and cost only. Resumes and keys stay in encrypted secrets, and the score cache lives in the Actions cache, which isn't public.
- GitHub pauses scheduled workflows after 60 days without commits to the repo; re-enable it from the Actions tab.
- The same pipeline runs locally: `ajs search --config search.toml --resume resume.md --resume-grc resume_grc.md --shortlist --email`.

## Privacy

- Your resume and job descriptions are sent to the Anthropic API to be scored. Nothing else leaves your machine, except the row you choose to log to Google Sheets.
- `.gitignore` excludes resumes, service account keys, `.env`, the `out/` folder, and local CSV trackers, so personal data doesn't get committed by accident.
- The resume and job in `examples/` are fictional.

## Development

```bash
pip install -e ".[dev]"
pytest -q        # offline tests; no API key needed
```

## Roadmap

- Workday and SmartRecruiters feeds
- Learn from your Apply / Skip decisions in the Daily Shortlist tab
- LinkedIn job-alert emails as a source (parsed from Gmail, no scraping)
- Follow-up reminders from the tracker's Status column
- An MCP server so the same tools work inside Claude Desktop

## License

MIT
