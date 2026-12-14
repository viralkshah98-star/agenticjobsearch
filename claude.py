"""Thin wrapper around the Anthropic SDK: structured outputs + refusal fallbacks."""

from __future__ import annotations

import os
from typing import TypeVar

import anthropic
from pydantic import BaseModel

DEFAULT_MODEL = "claude-opus-5-5"
T = TypeVar("T", bound=BaseModel)


class ClaudeError(RuntimeError):
    pass


def model_name() -> str:
    return os.environ.get("AJS_MODEL") or DEFAULT_MODEL


def ask(system: str, prompt: str, schema: type[T], *, effort: str = "medium",
        client: anthropic.Anthropic | None = None) -> T:
    """Send one request and return a validated instance of `schema`."""
    client = client or anthropic.Anthropic()  # API key or `ant auth login` profile
    response = client.beta.messages.parse(
        model=model_name(),
        max_tokens=16000,
        system=system,
        messages=[{"role": "user", "content": prompt}],
        output_config={"effort": effort},
        output_format=schema,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
    )
    if response.stop_reason == "refusal":
        raise ClaudeError("Claude declined this request.")
    if response.stop_reason == "max_tokens":
        raise ClaudeError("Response was cut off; try a shorter job description.")
    if response.parsed_output is None:
        raise ClaudeError("Claude returned no structured output.")
    return response.parsed_output
