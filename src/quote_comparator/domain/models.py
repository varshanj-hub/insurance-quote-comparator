"""Domain models: the shared vocabulary of the system. No I/O, no frameworks."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field, field_validator


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def utcnow() -> datetime:
    return datetime.now(UTC)


# --------------------------------------------------------------------------- provenance
class SourceRef(BaseModel):
    """Where a value came from in the source PDF. Located by Python, not by the LLM."""

    page: int | None = None
    section: str | None = None
    text: str | None = None
    score: float = 0.0
    found: bool = False


# --------------------------------------------------------------------------- terms
TermKind = Literal[
    "flat",
    "percent_of_loss",
    "percent_of_claim",
    "percent_of_si",
    "included",
    "nil",
    "not_covered",
    "other",
]


class Term(BaseModel):
    """A deductible or a limit: exact wording plus a structured reading of it."""

    wording: str = Field(description="Exact wording as printed in the quote, including qualifiers")
    kind: TermKind = "other"
    amount: float | None = Field(default=None, description="Flat amount in quote currency")
    rate: float | None = Field(default=None, description="Percentage as a fraction, e.g. 0.05 for 5%")
    minimum: float | None = None
    maximum: float | None = None


class SumInsuredItem(BaseModel):
    description: str
    amount: float


class Premium(BaseModel):
    """Premium figures exactly as stated on the quote."""

    base_rate: float | None = Field(default=None, description="Annual rate as a fraction of TSI, e.g. 0.00125")
    base_premium: float | None = None
    terrorism_premium: float | None = None
    net_premium: float | None = None
    vat: float | None = None
    fees: float | None = None
    gross_premium: float | None = Field(default=None, description="Total payable as stated")


class Deductible(BaseModel):
    peril: str = Field(description="Peril name exactly as written by the insurer")
    term: Term
    source: SourceRef | None = None


ClauseCategory = Literal["extension", "warranty", "exclusion", "subjectivity"]


class Clause(BaseModel):
    name: str = Field(description="Clause / extension name exactly as written by the insurer")
    category: ClauseCategory
    wording: str = Field(description="Limit or condition wording exactly as printed ('Included' if none)")
    term: Term | None = None
    source: SourceRef | None = None


class ExtractedQuote(BaseModel):
    """What the extraction step returns for one PDF."""

    insurer: str
    status: Literal["quoted", "declined"] = "quoted"
    decline_reason: str | None = None
    reference: str | None = None
    revision: int = Field(default=1, description="Revision number if the quote says 'Revision 2' etc.")
    issue_date: str | None = None
    validity_days: int | None = None
    currency: str | None = "AED"  # None = not stated (e.g. a declined quote offers no terms, so no currency)
    insured_name: str | None = None
    risk_location: str | None = None
    period_months: int | None = 12
    policy_wording: str | None = None
    valuation_basis: str | None = None
    sums_insured: list[SumInsuredItem] = Field(default_factory=list)
    total_sum_insured: float | None = None
    premium: Premium | None = None
    deductibles: list[Deductible] = Field(default_factory=list)
    clauses: list[Clause] = Field(default_factory=list)

    @field_validator("currency", mode="before")
    @classmethod
    def _blank_currency_is_not_stated(cls, value: object) -> object:
        # Structured output cannot always return null for a string, so "" also means "not stated".
        if isinstance(value, str) and not value.strip():
            return None
        return value


class Quote(ExtractedQuote):
    """A stored quote: extraction result + identity + provenance."""

    quote_id: str = Field(default_factory=new_id)
    submission_id: str = ""
    source_file: str = ""
    file_hash: str = ""
    superseded: bool = False
    premium_sources: dict[str, SourceRef] = Field(default_factory=dict)
    page_count: int = 0

    @property
    def label(self) -> str:
        return self.insurer if self.revision == 1 else f"{self.insurer} (rev {self.revision})"

    def clauses_in(self, category: ClauseCategory) -> list[Clause]:
        return [c for c in self.clauses if c.category == category]


# --------------------------------------------------------------------------- flags
class Severity(StrEnum):
    CRITICAL = "critical"
    WARNING = "warning"
    INFO = "info"


class Flag(BaseModel):
    flag_id: str = Field(default_factory=new_id)
    code: str
    severity: Severity
    message: str
    insurer: str | None = None
    quote_id: str | None = None
    resolution: str | None = None
    resolved_by: str | None = None

    @property
    def open(self) -> bool:
        return self.resolution is None


# --------------------------------------------------------------------------- clause matching
class ClauseGroup(BaseModel):
    """A set of clause names (from different insurers) treated as the same coverage."""

    group_id: str = Field(default_factory=new_id)
    category: ClauseCategory
    canonical_name: str
    members: list[str] = Field(description="Exact clause names belonging to this group")
    origin: Literal["library", "suggested", "single"] = "single"
    confidence: float = 1.0
    confirmed: bool = True
    reason: str | None = None


class MatchSuggestion(BaseModel):
    category: ClauseCategory
    canonical_name: str
    members: list[str]
    confidence: float = Field(ge=0, le=1)
    reason: str


class MatchSuggestions(BaseModel):
    suggestions: list[MatchSuggestion] = Field(default_factory=list)


# --------------------------------------------------------------------------- requirements
class ClientRequirements(BaseModel):
    budget_max: float | None = Field(default=None, description="Maximum acceptable gross premium")
    must_have: list[str] = Field(default_factory=list, description="Coverages that must be included")
    max_aop_deductible: float | None = None
    financed: bool = False
    notes: str = ""


# --------------------------------------------------------------------------- comparison
CellStatus = Literal["provided", "missing", "value", "declined", "flag", "empty"]


class Cell(BaseModel):
    text: str
    status: CellStatus = "value"
    number: float | None = None
    source: SourceRef | None = None
    exact_name: str | None = None


class Row(BaseModel):
    section: str
    label: str
    key: str = ""
    cells: list[Cell]
    note: str = ""


class InsurerColumn(BaseModel):
    quote_id: str
    label: str
    declined: bool = False


class ComparisonMatrix(BaseModel):
    columns: list[InsurerColumn]
    rows: list[Row]
    scenario_losses: list[float] = Field(default_factory=list)


class InsurerSnapshot(BaseModel):
    """Compact per-insurer facts used for recommendation, chat and the Word summary."""

    quote_id: str
    label: str
    declined: bool = False
    currency: str | None = "AED"  # None for a declined quote
    gross_stated: float | None = None
    gross_calculated: float | None = None
    total_sum_insured: float | None = None
    coverage_provided: int = 0
    coverage_total: int = 0
    warranties: int = 0
    terrorism_covered: bool = False
    aop_deductible: str | None = None
    storm_deductible: str | None = None
    scenario_deductibles: dict[str, float | None] = Field(default_factory=dict)
    validity_days: int | None = None
    open_flags: list[str] = Field(default_factory=list)
    missing_coverages: list[str] = Field(default_factory=list)
    unique_coverages: list[str] = Field(default_factory=list)


# --------------------------------------------------------------------------- recommendation
class InsurerAssessment(BaseModel):
    insurer: str
    strengths: list[str] = Field(default_factory=list)
    weaknesses: list[str] = Field(default_factory=list)


class Recommendation(BaseModel):
    recommended_insurer: str
    alternative_insurer: str | None = None
    executive_summary: str
    rationale: list[str] = Field(default_factory=list)
    requirement_fit: list[str] = Field(default_factory=list)
    assessments: list[InsurerAssessment] = Field(default_factory=list)
    next_steps: list[str] = Field(default_factory=list)
    unverified_figures: list[str] = Field(default_factory=list)


# --------------------------------------------------------------------------- chat
class Citation(BaseModel):
    insurer: str
    page: int | None = None
    section: str | None = None
    quote: str = Field(description="Short exact excerpt from the quote supporting the answer")
    valid: bool = False


class ChatAnswer(BaseModel):
    answer: str
    citations: list[Citation] = Field(default_factory=list)
    calculation: str | None = Field(
        default=None, description="Optional arithmetic expression to evaluate, e.g. '20210 - 18320'"
    )
    not_found: bool = False


# --------------------------------------------------------------------------- submission / workflow
class SubmissionStatus(StrEnum):
    PROCESSING = "processing"
    NEEDS_REVIEW = "needs_review"
    DRAFT_READY = "draft_ready"
    REVIEWED = "reviewed"
    APPROVED = "approved"
    FAILED = "failed"


class Submission(BaseModel):
    submission_id: str = Field(default_factory=new_id)
    client_name: str
    building_name: str
    requirements: ClientRequirements = Field(default_factory=ClientRequirements)
    status: SubmissionStatus = SubmissionStatus.PROCESSING
    flags: list[Flag] = Field(default_factory=list)
    clause_groups: list[ClauseGroup] = Field(default_factory=list)
    comparison: ComparisonMatrix | None = None
    snapshots: list[InsurerSnapshot] = Field(default_factory=list)
    recommendation: Recommendation | None = None
    outputs: dict[str, str] = Field(default_factory=dict)
    reviewed_by: str | None = None
    approved_by: str | None = None
    error: str | None = None
    uploads: list[dict[str, str]] = Field(
        default_factory=list, description="Stored upload files ({name, path}), kept so processing can be retried"
    )
    created_at: datetime = Field(default_factory=utcnow)

    def open_critical_flags(self) -> list[Flag]:
        return [f for f in self.flags if f.open and f.severity == Severity.CRITICAL]

    def pending_groups(self) -> list[ClauseGroup]:
        return [g for g in self.clause_groups if not g.confirmed]


class AuditEvent(BaseModel):
    event_id: str = Field(default_factory=new_id)
    submission_id: str | None = None
    actor: str
    action: str
    detail: dict[str, object] = Field(default_factory=dict)
    at: datetime = Field(default_factory=utcnow)


class ParsedPage(BaseModel):
    number: int
    text: str
    lines: list[str] = Field(default_factory=list)
    headings: dict[int, str] = Field(default_factory=dict, description="line index -> heading in force")


class ParsedDocument(BaseModel):
    file_name: str
    file_hash: str
    pages: list[ParsedPage]
    suspicious_text: list[str] = Field(default_factory=list)

    @property
    def full_text(self) -> str:
        return "\n\n".join(f"[Page {p.number}]\n{p.text}" for p in self.pages)
