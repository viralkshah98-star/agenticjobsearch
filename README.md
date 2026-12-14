# agenticjobsearch

[![CI](https://github.com/viralkshah98-star/agenticjobsearch/actions/workflows/ci.yml/badge.svg)](https://github.com/viralkshah98-star/agenticjobsearch/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.10%2B-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

A small command-line tool that uses Claude to do the two most repetitive parts of a job search:

1. **Score fit.** Compare your resume with a job description, requirement by requirement, and get an honest 0 to 100 score with the evidence behind it.
2. **Draft outreach.** Write a short LinkedIn note, LinkedIn message, or email to a hiring manager that leads with your most relevant experience.

It can also log each scored role to a local CSV or a Google Sheet, so your tracker stays current without copy-and-paste.

> **What it does not do:** it doesn't apply to jobs, send messages, or scrape job boards. Every draft is for you to review and send yourself.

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
| `cli.py` | Commands: `score`, `outreach`, `run` |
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

Each run appends: `Date, Company, Role, Score, Verdict, Source, Status, Summary`.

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

- Batch mode: score a folder of saved postings and rank them
- Follow-up reminders from the tracker's Status column
- An MCP server so the same tools work inside Claude Desktop

## License

MIT
