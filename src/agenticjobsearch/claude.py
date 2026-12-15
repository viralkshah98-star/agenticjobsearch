"""Thin wrapper around the Anthropic SDK: structured outputs, refusal fallbacks, batches, cost."""

from __future__ import annotations

import os
import sys
import time
from typing import Callable, TypeVar

import anthropic
from pydantic import BaseModel, ValidationError

DEFAULT_MODEL = "claude-opus-5-5"
TRIAGE_MODEL = "claude-haiku-5-5"
T = TypeVar("T", bound=BaseModel)

# USD per million tokens (input, output). Batch requests are billed at half these rates.
PRICES = {
    "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
}
# Models that accept the server-side refusal fallback.
FALLBACK_MODELS = {"claude-opus-5-5", "claude-sonnet-5-5"}


class ClaudeError(RuntimeError):
    pass


def model_name() -> str:
    return os.environ.get("AJS_MODEL") or DEFAULT_MODEL


def cost_of(model: str, usage, batch: bool = False) -> float:
    """Dollar cost of one response's usage. Unknown models are priced like Opus to stay safe."""
    p_in, p_out = PRICES.get(model, PRICES["claude-opus-5-5"])
    tokens_in = (getattr(usage, "input_tokens", 0) or 0) + (getattr(usage, "cache_creation_input_tokens", 0) or 0) * 1.25 \
        + (getattr(usage, "cache_read_input_tokens", 0) or 0) * 0.1
    cost = (tokens_in * p_in + (getattr(usage, "output_tokens", 0) or 0) * p_out) / 1_000_000
    return cost / 2 if batch else cost


def _check(stop_reason: str | None) -> None:
    if stop_reason == "refusal":
        raise ClaudeError("Claude declined this request.")
    if stop_reason == "max_tokens":
        raise ClaudeError("Response was cut off; try a shorter job description.")


def ask(system: str, prompt: str, schema: type[T], *, effort: str = "medium", model: str | None = None,
        max_tokens: int = 16000, on_cost: Callable[[float], None] | None = None,
        client: anthropic.Anthropic | None = None) -> T:
    """Send one request and return a validated instance of `schema`."""
    client = client or anthropic.Anthropic()  # API key or `ant auth login` profile
    model = model or model_name()
    kwargs = dict(model=model, max_tokens=max_tokens, system=system,
                  messages=[{"role": "user", "content": prompt}],
                  output_config={"effort": effort}, output_format=schema)
    if model in FALLBACK_MODELS:
        response = client.beta.messages.parse(**kwargs, betas=["server-side-fallback-2026-07-01"],
                                              fallbacks="default")
    else:
        response = client.messages.parse(**kwargs)
    if on_cost:
        on_cost(cost_of(model, response.usage))
    _check(response.stop_reason)
    if response.parsed_output is None:
        raise ClaudeError("Claude returned no structured output.")
    return response.parsed_output


def ask_batch(requests: dict[str, tuple[str, str]], schema: type[T], *, effort: str = "medium",
              model: str | None = None, max_tokens: int = 16000, timeout_s: int = 3600, poll_s: int = 30,
              on_cost: Callable[[float], None] | None = None, client: anthropic.Anthropic | None = None,
              log: Callable[[str], None] = lambda m: print(m, file=sys.stderr)) -> dict[str, T]:
    """Run many requests through the Message Batches API (half price).

    `requests` maps an id to (system, prompt). Returns parsed results by id; failed or
    unfinished ones are left out. If the batch has not ended after `timeout_s`, it is
    canceled and whatever finished is returned.
    """
    if not requests:
        return {}
    from anthropic.lib._parse._transform import transform_schema

    client = client or anthropic.Anthropic()
    model = model or model_name()
    fmt = {"type": "json_schema", "schema": transform_schema(schema)}
    ids = list(requests)  # custom_id must be short and simple, so send positions instead of URLs
    batch = client.messages.batches.create(requests=[
        {"custom_id": f"r{i}", "params": {
            "model": model, "max_tokens": max_tokens, "system": system,
            "messages": [{"role": "user", "content": prompt}],
            "output_config": {"effort": effort, "format": fmt}}}
        for i, (system, prompt) in enumerate(requests[k] for k in ids)])
    log(f"Submitted batch {batch.id} with {len(ids)} requests.")
    deadline = time.monotonic() + timeout_s
    while batch.processing_status != "ended":
        if time.monotonic() > deadline:
            log("Batch is taking too long; canceling it and keeping what finished.")
            client.messages.batches.cancel(batch.id)
            while batch.processing_status != "ended":
                time.sleep(poll_s)
                batch = client.messages.batches.retrieve(batch.id)
            break
        time.sleep(poll_s)
        batch = client.messages.batches.retrieve(batch.id)

    out: dict[str, T] = {}
    for result in client.messages.batches.results(batch.id):
        key = ids[int(result.custom_id[1:])]
        if result.result.type != "succeeded":
            log(f"warning: batch request for {key} {result.result.type}")
            continue
        msg = result.result.message
        if on_cost:
            on_cost(cost_of(model, msg.usage, batch=True))
        if msg.stop_reason in ("refusal", "max_tokens"):
            log(f"warning: batch request for {key} stopped with {msg.stop_reason}")
            continue
        text = next((b.text for b in msg.content if b.type == "text"), "")
        try:
            out[key] = schema.model_validate_json(text)
        except ValidationError:
            log(f"warning: batch request for {key} returned invalid JSON")
    return out
