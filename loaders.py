"""Load resume and job description text from files, URLs, or stdin."""

from __future__ import annotations

import html
import re
import sys
from pathlib import Path

import httpx

MAX_CHARS = 60_000


def read_pdf(path: Path) -> str:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


def html_to_text(raw: str) -> str:
    raw = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", raw)
    raw = re.sub(r"(?i)<br\s*/?>|</(p|div|li|h[1-6])>", "\n", raw)
    raw = re.sub(r"<[^>]+>", " ", raw)
    text = html.unescape(raw)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()


def load_text(source: str) -> str:
    """Return text from a path (.pdf/.txt/.md), an http(s) URL, or '-' for stdin."""
    if source == "-":
        text = sys.stdin.read()
    elif source.startswith(("http://", "https://")):
        resp = httpx.get(source, follow_redirects=True, timeout=30,
                         headers={"User-Agent": "agenticjobsearch/0.1"})
        resp.raise_for_status()
        text = html_to_text(resp.text) if "html" in resp.headers.get("content-type", "") else resp.text
    else:
        path = Path(source).expanduser()
        if not path.exists():
            raise FileNotFoundError(f"No such file: {path}")
        text = read_pdf(path) if path.suffix.lower() == ".pdf" else path.read_text(encoding="utf-8")
    text = text.strip()
    if not text:
        raise ValueError(f"No text could be read from {source!r}")
    if len(text) > MAX_CHARS:
        raise ValueError(
            f"{source!r} is {len(text):,} characters; trim it below {MAX_CHARS:,} "
            "(job pages often include unrelated listings)."
        )
    return text
