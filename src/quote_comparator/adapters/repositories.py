"""Repository implementations of the domain ports (SQLAlchemy Core, JSON documents)."""

from __future__ import annotations

import builtins
import threading
from datetime import UTC, datetime

from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

from quote_comparator.adapters import db
from quote_comparator.domain.models import (
    AuditEvent,
    ClauseGroup,
    ParsedDocument,
    Quote,
    Submission,
)


class SqlSubmissionRepository:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self._lock = threading.Lock()

    def save(self, submission: Submission) -> None:
        data = submission.model_dump(mode="json")
        values = {
            "client_name": submission.client_name,
            "building_name": submission.building_name,
            "status": submission.status.value,
            "data": data,
            "updated_at": datetime.now(UTC),
        }
        with self._lock, self.engine.begin() as conn:
            exists = conn.execute(
                select(db.submissions.c.submission_id).where(db.submissions.c.submission_id == submission.submission_id)
            ).first()
            if exists:
                conn.execute(
                    update(db.submissions)
                    .where(db.submissions.c.submission_id == submission.submission_id)
                    .values(**values)
                )
            else:
                conn.execute(insert(db.submissions).values(submission_id=submission.submission_id, **values))

    def get(self, submission_id: str) -> Submission | None:
        with self.engine.connect() as conn:
            row = conn.execute(
                select(db.submissions.c.data).where(db.submissions.c.submission_id == submission_id)
            ).first()
        return Submission.model_validate(row[0]) if row else None

    def list(self, client_name: str | None = None) -> list[Submission]:
        stmt = select(db.submissions.c.data).order_by(db.submissions.c.created_at)
        if client_name:
            stmt = stmt.where(db.submissions.c.client_name == client_name)
        with self.engine.connect() as conn:
            return [Submission.model_validate(r[0]) for r in conn.execute(stmt)]

    def in_status_since(self, status: str, updated_before: datetime) -> builtins.list[Submission]:
        stmt = (
            select(db.submissions.c.data)
            .where(db.submissions.c.status == status, db.submissions.c.updated_at < updated_before)
            .order_by(db.submissions.c.created_at)
        )
        with self.engine.connect() as conn:
            return [Submission.model_validate(r[0]) for r in conn.execute(stmt)]


class SqlQuoteRepository:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self._lock = threading.Lock()

    def save(self, quote: Quote) -> None:
        values = {
            "submission_id": quote.submission_id,
            "insurer": quote.insurer,
            "file_hash": quote.file_hash,
            "superseded": quote.superseded,
            "gross_premium": quote.premium.gross_premium if quote.premium else None,
            "data": quote.model_dump(mode="json"),
        }
        with self._lock, self.engine.begin() as conn:
            conn.execute(delete(db.quotes).where(db.quotes.c.quote_id == quote.quote_id))
            conn.execute(insert(db.quotes).values(quote_id=quote.quote_id, **values))

    def get(self, quote_id: str) -> Quote | None:
        with self.engine.connect() as conn:
            row = conn.execute(select(db.quotes.c.data).where(db.quotes.c.quote_id == quote_id)).first()
        return Quote.model_validate(row[0]) if row else None

    def for_submission(self, submission_id: str, include_superseded: bool = False) -> list[Quote]:
        stmt = select(db.quotes.c.data).where(db.quotes.c.submission_id == submission_id)
        if not include_superseded:
            stmt = stmt.where(db.quotes.c.superseded.is_(False))
        with self.engine.connect() as conn:
            items = [Quote.model_validate(r[0]) for r in conn.execute(stmt)]
        return sorted(items, key=lambda q: (q.insurer, q.revision))

    def delete_for_submission(self, submission_id: str, keep: set[str] | None = None) -> int:
        stmt = delete(db.quotes).where(db.quotes.c.submission_id == submission_id)
        if keep:
            stmt = stmt.where(db.quotes.c.quote_id.not_in(keep))
        with self._lock, self.engine.begin() as conn:
            return conn.execute(stmt).rowcount

    def by_hash(self, file_hash: str) -> Quote | None:
        with self.engine.connect() as conn:
            row = conn.execute(select(db.quotes.c.data).where(db.quotes.c.file_hash == file_hash).limit(1)).first()
        return Quote.model_validate(row[0]) if row else None


class SqlDocumentStore:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self._lock = threading.Lock()

    def save(self, key: str, document: ParsedDocument) -> None:
        with self._lock, self.engine.begin() as conn:
            conn.execute(delete(db.documents).where(db.documents.c.file_hash == key))
            conn.execute(insert(db.documents).values(file_hash=key, data=document.model_dump(mode="json")))

    def get(self, key: str) -> ParsedDocument | None:
        with self.engine.connect() as conn:
            row = conn.execute(select(db.documents.c.data).where(db.documents.c.file_hash == key)).first()
        return ParsedDocument.model_validate(row[0]) if row else None


class SqlClauseLibrary:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def groups(self) -> list[ClauseGroup]:
        with self.engine.connect() as conn:
            return [ClauseGroup.model_validate(r[0]) for r in conn.execute(select(db.clause_library.c.data))]

    def add(self, group: ClauseGroup) -> None:
        with self.engine.begin() as conn:
            conn.execute(delete(db.clause_library).where(db.clause_library.c.group_id == group.group_id))
            conn.execute(
                insert(db.clause_library).values(
                    group_id=group.group_id,
                    category=group.category,
                    canonical_name=group.canonical_name,
                    data=group.model_dump(mode="json"),
                )
            )

    def seed(self, groups: list[ClauseGroup]) -> int:
        """Add seed groups that are not already present (by category + canonical name)."""
        existing = {(g.category, g.canonical_name.lower()) for g in self.groups()}
        added = 0
        for g in groups:
            if (g.category, g.canonical_name.lower()) not in existing:
                self.add(g)
                added += 1
        return added


class SqlAuditLog:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def record(self, event: AuditEvent) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                insert(db.audit_events).values(
                    event_id=event.event_id,
                    submission_id=event.submission_id,
                    actor=event.actor,
                    action=event.action,
                    detail=event.model_dump(mode="json")["detail"],
                    at=event.at,
                )
            )

    def events(self, submission_id: str | None = None) -> list[AuditEvent]:
        stmt = select(db.audit_events).order_by(db.audit_events.c.at)
        if submission_id:
            stmt = stmt.where(db.audit_events.c.submission_id == submission_id)
        with self.engine.connect() as conn:
            return [
                AuditEvent(
                    event_id=r.event_id,
                    submission_id=r.submission_id,
                    actor=r.actor,
                    action=r.action,
                    detail=r.detail,
                    # SQLite drops the UTC offset on storage; PostgreSQL keeps it. Return UTC-aware times on both.
                    at=r.at if r.at.tzinfo else r.at.replace(tzinfo=UTC),
                )
                for r in conn.execute(stmt)
            ]


class SqlMetrics:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def record(self, name: str, value: float, labels: dict[str, object]) -> None:
        with self.engine.begin() as conn:
            conn.execute(insert(db.metrics).values(name=name, value=value, labels=labels))

    def summary(self) -> dict[str, dict[str, float]]:
        stmt = select(
            db.metrics.c.name, func.count(), func.avg(db.metrics.c.value), func.sum(db.metrics.c.value)
        ).group_by(db.metrics.c.name)
        with self.engine.connect() as conn:
            return {
                name: {
                    "count": float(n),
                    "avg": round(float(avg or 0), 3),
                    "sum": round(float(total or 0), 3),
                }
                for name, n, avg, total in conn.execute(stmt)
            }


class SqlUsageCounter:
    """Daily LLM call counter, used to stay inside free-tier quotas."""

    def __init__(self, engine: Engine, limit: int) -> None:
        self.engine = engine
        self.limit = limit
        self._lock = threading.Lock()

    def _today(self) -> str:
        return datetime.now(UTC).strftime("%Y-%m-%d")

    def used_today(self) -> int:
        with self.engine.connect() as conn:
            row = conn.execute(select(db.llm_usage.c.calls).where(db.llm_usage.c.day == self._today())).first()
        return int(row[0]) if row else 0

    def consume(self) -> None:
        """Count one call, or raise if today's limit is reached.

        Atomic in the database (conditional UPDATE), so separate processes (API, CLI, several workers) sharing the
        database cannot together go over the limit.
        """
        day = self._today()
        with self._lock:
            for _ in range(2):
                with self.engine.begin() as conn:
                    bumped = conn.execute(
                        update(db.llm_usage)
                        .where(db.llm_usage.c.day == day, db.llm_usage.c.calls < self.limit)
                        .values(calls=db.llm_usage.c.calls + 1)
                    ).rowcount
                if bumped:
                    return
                if self.limit <= 0 or self.used_today() > 0:
                    break  # a row exists, so the limit is reached
                try:
                    with self.engine.begin() as conn:
                        conn.execute(insert(db.llm_usage).values(day=day, calls=1))
                    return
                except IntegrityError:
                    continue  # another process created today's row first: retry the conditional update
        raise RuntimeError(
            f"Daily LLM call limit reached ({self.limit}). Try again tomorrow or raise MAX_LLM_CALLS_PER_DAY."
        )
