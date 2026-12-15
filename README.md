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
    C[search.toml<br/>titles, locations,<br/>visa needs, companies] --> F
    F["Fetch open roles<br/>Greenhouse / Lever / Ashby<br/>public JSON feeds"] --> P["Prefilter (free)<br/>title + location keywords"]
    P --> V["Sponsorship check (free)<br/>posting text + optional<br/>H-1B history CSV"]
    V --> K{Cached?}
    K -->|yes| RK
    K -->|no, up to max_to_score| S["Claude scores fit<br/>+ reads sponsorship"]
    S --> RK[Rank by score]
    RK --> OUT[Table / CSV / Google Sheet]
```

Only roles that survive the free filters reach Claude, and each score is cached by posting URL, so a daily re-run only pays for new postings.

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
| `search.py` | Config, prefilter, scoring budget, cache, ranking |
| `sources.py` | Greenhouse, Lever and Ashby job feed readers |
| `sponsorship.py` | Visa sponsorship signals from postings and H-1B history |
| `claude.py` | One wrapper around the Anthropic SDK |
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
ajs search --resume resume.pdf --dry-run          # free: fetch + filter, no Claude calls
ajs search --resume resume.pdf --log-csv ranked.csv
```

Example output:

```text
| # | Score | Company | Role | Location | Visa | Link |
|---|---|---|---|---|---|---|
| 1 | 88 strong | ExampleCo | Forward Deployed Engineer | New York, NY | not mentioned (H-1B history: 140) | https://... |
| 2 | 79 good | Acme AI | Senior Solutions Engineer | Remote (US) | offered | https://... |
```

To add a company, open its careers page and look at the job links. `job-boards.greenhouse.io/acme` means `ats = "greenhouse"`, `slug = "acme"`; `jobs.lever.co/acme` is Lever; `jobs.ashbyhq.com/acme` is Ashby. Companies on Workday or their own systems aren't supported yet.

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
- A scheduled GitHub Action that runs the search daily and posts new matches
- Follow-up reminders from the tracker's Status column
- An MCP server so the same tools work inside Claude Desktop

## License

MIT
