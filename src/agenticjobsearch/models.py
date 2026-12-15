"""Typed outputs returned by Claude (validated with structured outputs)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class Requirement(BaseModel):
    requirement: str = Field(description="A requirement or qualification from the job description.")
    evidence: str = Field(description="Resume evidence that meets it, or an empty string if none.")
    status: Literal["met", "partial", "missing"]


class FitReport(BaseModel):
    company: str = Field(description="Hiring company, or 'Unknown' if not stated.")
    role: str = Field(description="Job title as written in the posting.")
    score: int = Field(description="Overall fit from 0 to 100.")
    verdict: Literal["strong", "good", "stretch", "skip"]
    summary: str = Field(description="Two or three sentences explaining the score.")
    requirements: list[Requirement]
    talking_points: list[str] = Field(description="Specific resume points to lead with for this role.")
    gaps: list[str] = Field(description="Gaps to address honestly in outreach or interviews.")
    sponsorship: Literal["offered", "not_offered", "not_mentioned"] = Field(
        description="What the posting says about visa/H-1B sponsorship or work authorization.")
    sponsorship_evidence: str = Field(description="Quote from the posting about sponsorship, or empty.")


class Outreach(BaseModel):
    subject: str = Field(description="Email subject line, or an empty string for LinkedIn.")
    message: str
