"""Everything the pipeline needs, expressed as ports. Built by quote_comparator.bootstrap."""

from __future__ import annotations

from dataclasses import dataclass, field

from quote_comparator.domain.ports import (
    AuditLog,
    ClauseLibrary,
    DocumentStore,
    FileStore,
    LanguageModel,
    QuoteRepository,
    SubmissionRepository,
)


@dataclass
class PipelineDeps:
    llm: LanguageModel
    submissions: SubmissionRepository
    quotes: QuoteRepository
    documents: DocumentStore
    library: ClauseLibrary
    audit: AuditLog
    files: FileStore
    scenario_losses: list[float] = field(default_factory=lambda: [100_000, 1_000_000, 5_000_000])
    ai_recommendation_enabled: bool = True
