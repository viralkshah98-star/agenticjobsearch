"""Offline tests: no API key or network needed."""

from pathlib import Path

import pytest

from agenticjobsearch import cli, render, tracker
from agenticjobsearch.loaders import html_to_text, load_text
from agenticjobsearch.models import FitReport, Outreach, Requirement

EXAMPLES = Path(__file__).parent.parent / "examples"

REPORT = FitReport(
    company="Example AI Co.", role="Forward Deployed Engineer", score=82, verdict="good",
    summary="Strong customer-facing and LLM experience; Kubernetes is a gap.",
    requirements=[
        Requirement(requirement="Python and REST APIs", evidence="Debugged API issues", status="met"),
        Requirement(requirement="Kubernetes", evidence="", status="missing"),
    ],
    talking_points=["Built an LLM agent that saves ~30 min per SE weekly"],
    gaps=["No Kubernetes experience listed"],
    sponsorship="not_mentioned", sponsorship_evidence="",
)


def test_html_to_text_strips_markup():
    raw = "<html><style>x{}</style><h1>Role</h1><p>Python &amp; APIs</p><script>bad()</script></html>"
    text = html_to_text(raw)
    assert "Role" in text and "Python & APIs" in text
    assert "bad()" not in text and "x{}" not in text


def test_load_text_reads_examples():
    assert "Forward Deployed Engineer" in load_text(str(EXAMPLES / "sample_job.txt"))


def test_load_text_missing_file():
    with pytest.raises(FileNotFoundError):
        load_text("does-not-exist.txt")


def test_report_markdown():
    md = render.report_md(REPORT)
    assert "82/100" in md and "[x] Python and REST APIs" in md and "[ ] Kubernetes" in md


def test_csv_logging(tmp_path):
    path = tmp_path / "apps.csv"
    tracker.log_csv(path, tracker.to_row(REPORT, "examples/sample_job.txt"))
    tracker.log_csv(path, tracker.to_row(REPORT, "https://example.com/job"))
    lines = path.read_text().splitlines()
    assert lines[0].startswith("Date,Company,Role") and len(lines) == 3
    assert "sample_job.txt" in lines[1] and "https://example.com/job" in lines[2]


def test_cli_run_end_to_end(tmp_path, monkeypatch, capsys):
    def fake_ask(system, prompt, schema, **_):
        return REPORT if schema is FitReport else Outreach(subject="", message="Hi there, quick note.")

    monkeypatch.setattr(cli, "ask", fake_ask)
    code = cli.main(["run", "--resume", str(EXAMPLES / "sample_resume.md"),
                     "--job", str(EXAMPLES / "sample_job.txt"),
                     "--out", str(tmp_path), "--log-csv", str(tmp_path / "a.csv")])
    assert code == 0
    assert "Linkedin-Message draft" in capsys.readouterr().out
    assert list(tmp_path.glob("*.md")) and (tmp_path / "a.csv").exists()
