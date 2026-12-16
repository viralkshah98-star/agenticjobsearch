"""Typed outputs returned by Claude (validated with structured outputs)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


Track = Literal["security", "grc"]
TRACK_HELP = ("Which resume fits this role best: 'security' (Security Solutions Engineer / Forward Deployed "
              "Engineer) or 'grc' (GRC / compliance / risk).")


class Triage(BaseModel):
    """Quick, cheap first look at a posting before any full scoring."""
    relevant: bool = Field(description="True if this is a role the candidate is targeting and plausibly qualified for.")
    score: int = Field(description="Rough fit from 0 to 100.")
    resume_track: Track = Field(description=TRACK_HELP)
    reason: str = Field(description="One short sentence explaining the score.")


class Requirement(BaseModel):
    requirement: str = Field(description="A requirement or qualification from the job description.")
    evidence: str = Field(description="Resume evidence that meets it, or an empty string if none.")
    status: Literal["met", "partial", "missing"]


class FitReport(BaseModel):
    company: str = Field(description="Hiring company, or 'Unknown' if not stated.")
    role: str = Field(description="Job title as written in the posting.")
    score: int = Field(description="Overall fit from 0 to 100.")
    verdict: Literal["strong", "good", "stretch", "skip"]
    summary: str = Field(description=(
        "Two short sentences, written to the candidate as 'you': what this role is, then the main "
        "reason it fits or the biggest gap. Do not recap the candidate's background or name them."))
    requirements: list[Requirement]
    talking_points: list[str] = Field(description="Specific resume points to lead with for this role.")
    gaps: list[str] = Field(description="Gaps to address honestly in outreach or interviews.")
    sponsorship: Literal["offered", "not_offered", "not_mentioned"] = Field(
        description="What the posting says about visa/H-1B sponsorship or work authorization.")
    sponsorship_evidence: str = Field(description="Quote from the posting about sponsorship, or empty.")
    resume_track: Track = Field(default="security", description=TRACK_HELP)
    track_confidence: float = Field(default=1.0, description="0 to 1: how sure you are about resume_track.")


class Outreach(BaseModel):
    subject: str = Field(description="Email subject line, or an empty string for LinkedIn.")
    message: str
