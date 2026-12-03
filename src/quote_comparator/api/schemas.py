"""Request/response shapes that differ from the domain models (domain models are reused elsewhere)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class ReviewRequest(BaseModel):
    groups: dict[str, bool] = Field(default_factory=dict, description="group_id -> confirm (true) / reject (false)")
    flags: dict[str, str] = Field(default_factory=dict, description="flag_id -> resolution text")


class ResolveFlagRequest(BaseModel):
    resolution: str = Field(min_length=3)


class CorrectionRequest(BaseModel):
    quote_id: str
    kind: Literal["deductible", "clause", "premium"]
    item: str = Field(description="Peril name, exact clause name, or premium field (e.g. gross_premium)")
    new_value: str
    reason: str = Field(min_length=3)


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=1000)


class VerifyRequest(BaseModel):
    quote_id: str
    item: str


class SubmissionSummary(BaseModel):
    submission_id: str
    client_name: str
    building_name: str
    status: str
    open_flags: int
    pending_matches: int
    recommended: str | None = None
    error: str | None = None


class Accepted(BaseModel):
    submission_id: str
    status: str
    message: str
