"""Ports: interfaces the services depend on. Implementations live in quote_comparator.adapters."""

from __future__ import annotations

import builtins
from datetime import datetime
from typing import Protocol

from quote_comparator.domain.models import (
    AuditEvent,
    ChatAnswer,
    ClauseGroup,
    ClientRequirements,
    ExtractedQuote,
    InsurerSnapshot,
    MatchSuggestions,
    ParsedDocument,
    Quote,
    Recommendation,
    Submission,
)


class LanguageModel(Protocol):
    """Task-level LLM interface. Every method is one LLM call (or none, if cached)."""

    name: str

    def extract_quote(self, document: ParsedDocument, feedback: str | None = None) -> ExtractedQuote:
        """feedback: validation errors from a previous attempt, for a corrective retry."""
        ...

    def suggest_matches(self, unmatched: dict[str, list[str]], category: str) -> MatchSuggestions:
        """unmatched: insurer -> clause names not yet grouped (one category)."""
        ...

    def recommend(
        self, snapshots: list[InsurerSnapshot], requirements: ClientRequirements, comparison_text: str
    ) -> Recommendation: ...

    def answer(self, question: str, context: str) -> ChatAnswer: ...


class SubmissionRepository(Protocol):
    def save(self, submission: Submission) -> None: ...

    def get(self, submission_id: str) -> Submission | None: ...

    def list(self, client_name: str | None = None) -> list[Submission]: ...

    def in_status_since(self, status: str, updated_before: datetime) -> builtins.list[Submission]:
        """Submissions in `status` whose last save was before `updated_before`."""
        ...


class QuoteRepository(Protocol):
    def save(self, quote: Quote) -> None: ...

    def get(self, quote_id: str) -> Quote | None: ...

    def for_submission(self, submission_id: str, include_superseded: bool = False) -> list[Quote]: ...

    def by_hash(self, file_hash: str) -> Quote | None: ...

    def delete_for_submission(self, submission_id: str, keep: set[str] | None = None) -> int:
        """Delete the submission's quotes except the ids in `keep`. Returns the number deleted."""
        ...


class ClauseLibrary(Protocol):
    def groups(self) -> list[ClauseGroup]: ...

    def add(self, group: ClauseGroup) -> None: ...


class AuditLog(Protocol):
    def record(self, event: AuditEvent) -> None: ...

    def events(self, submission_id: str | None = None) -> list[AuditEvent]: ...


class DocumentStore(Protocol):
    """Parsed PDF text (keyed by file hash) kept for provenance checks and chat context."""

    def save(self, key: str, document: ParsedDocument) -> None: ...

    def get(self, key: str) -> ParsedDocument | None: ...


class FileStore(Protocol):
    def put(self, relative_path: str, data: bytes) -> str: ...

    def path(self, relative_path: str) -> str: ...
