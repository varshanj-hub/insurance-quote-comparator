"""LangGraph checkpointer: PostgreSQL when DATABASE_URL is PostgreSQL, a SQLite file in DATA_DIR otherwise.

The PostgreSQL tests run when TEST_DATABASE_URL points at PostgreSQL (see tests/conftest.py); the rest always run.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from langgraph.checkpoint.sqlite import SqliteSaver
from sqlalchemy import text

from quote_comparator import application as app
from quote_comparator.adapters import db
from quote_comparator.bootstrap import Container, build_container
from quote_comparator.domain.models import ClientRequirements, SubmissionStatus
from quote_comparator.settings import Settings
from tests.conftest import B1, TEST_DATABASE_URL

needs_postgres = pytest.mark.skipif(
    not db.is_postgres(TEST_DATABASE_URL), reason="set TEST_DATABASE_URL to a PostgreSQL database"
)


# --------------------------------------------------------------------------- always
def test_backend_is_chosen_from_the_database_url() -> None:
    assert db.is_postgres("postgresql+psycopg://app:pw@db:5432/quotes")
    assert db.is_postgres("postgresql://app:pw@db/quotes")
    assert not db.is_postgres("sqlite:///data/app.sqlite")
    assert not db.is_postgres("")


def test_psycopg_conninfo_drops_the_sqlalchemy_driver_and_keeps_the_password() -> None:
    url = "postgresql+psycopg://app:p%40ss%2Fword@db.internal:5432/quotes"
    assert db.psycopg_conninfo(url) == "postgresql://app:p%40ss%2Fword@db.internal:5432/quotes"


def test_local_runs_keep_the_sqlite_checkpoint_file(tmp_path: Path) -> None:
    c = build_container(Settings(data_dir=tmp_path / "data", llm_provider="offline", database_url=""))
    try:
        assert isinstance(c.checkpointer, SqliteSaver)
        assert (tmp_path / "data" / "checkpoints.sqlite").exists()
    finally:
        c.close()


def test_alembic_ignores_only_the_langgraph_checkpoint_tables() -> None:
    source = Path("migrations/env.py").read_text("utf-8")
    assert "alembic_include_name as include_name" in source and source.count("include_name=include_name") == 2
    for name in db.CHECKPOINT_TABLES:
        assert db.alembic_include_name(name, "table", {}) is False
    for name in ("submissions", "quotes", "some_unexpected_table"):
        assert db.alembic_include_name(name, "table", {}) is True  # other drift is still reported
    assert db.alembic_include_name("checkpoints", "column", {}) is True


# --------------------------------------------------------------------------- PostgreSQL
def _checkpoint_rows(c: Container, thread_id: str) -> int:
    with c.engine.connect() as conn:
        return int(
            conn.execute(text("SELECT count(*) FROM checkpoints WHERE thread_id = :t"), {"t": thread_id}).scalar_one()
        )


def _submit(c: Container, files: list[tuple[str, bytes]]) -> tuple[str, list[dict[str, str]]]:
    sub, stored = app.create_submission(
        c, client_name="Client", building_name=B1, requirements=ClientRequirements(), files=files, actor="t"
    )
    return sub.submission_id, stored


@needs_postgres
def test_postgres_checkpointer_is_used_and_no_sqlite_file_is_written(container: Container, demo_files) -> None:  # type: ignore[no-untyped-def]
    from langgraph.checkpoint.postgres import PostgresSaver

    assert isinstance(container.checkpointer, PostgresSaver)
    sid, stored = _submit(container, demo_files[B1])
    assert app.process(container, sid, stored).status == SubmissionStatus.NEEDS_REVIEW
    assert _checkpoint_rows(container, sid) > 0
    assert not container.settings.checkpoint_path.exists()


@needs_postgres
def test_review_interrupt_resumes_from_postgres_on_another_instance(
    container: Container,
    demo_files,  # type: ignore[no-untyped-def]
    tmp_path: Path,
) -> None:
    sid, stored = _submit(container, demo_files[B1])
    sub = app.process(container, sid, stored)
    assert sub.status == SubmissionStatus.NEEDS_REVIEW and sub.pending_groups()
    paused = container.processing_graph.get_state({"configurable": {"thread_id": sid}})
    assert paused.next  # waiting at the review interrupt

    # A second API instance (e.g. after a restart or on another container) with its own, empty DATA_DIR:
    # only the database is shared, and the paused graph is still there.
    other = build_container(
        Settings(data_dir=tmp_path / "other", llm_provider="offline", database_url=TEST_DATABASE_URL)
    )
    try:
        done = app.submit_review(
            other,
            sid,
            groups={g.group_id: True for g in sub.pending_groups()},
            flags={f.flag_id: "checked" for f in sub.open_critical_flags()},
            actor="ali",
            role="reviewer",
        )
        assert done.status == SubmissionStatus.DRAFT_READY, done.error
        assert done.recommendation is not None
        assert not other.settings.checkpoint_path.exists()
        assert not other.processing_graph.get_state({"configurable": {"thread_id": sid}}).next  # finished
    finally:
        other.close()


@needs_postgres
def test_restart_recovery_and_retry_clear_the_postgres_checkpoint(container: Container, demo_files) -> None:  # type: ignore[no-untyped-def]
    sid, stored = _submit(container, demo_files[B1])
    assert app.process(container, sid, stored).status == SubmissionStatus.NEEDS_REVIEW
    assert _checkpoint_rows(container, sid) > 0

    # the server "restarts" while the submission is processing (e.g. a reprocess that was cut short)
    sub = app.get_submission(container, sid)
    sub.status = SubmissionStatus.PROCESSING
    container.deps.submissions.save(sub)
    with container.engine.begin() as conn:
        conn.execute(
            db.submissions.update()
            .where(db.submissions.c.submission_id == sid)
            .values(updated_at=datetime.now(UTC) - timedelta(minutes=1))
        )
    assert app.recover_interrupted(container, datetime.now(UTC)) == [sid]
    assert app.get_submission(container, sid).status == SubmissionStatus.FAILED

    _, files = app.retry(container, sid, actor="ali")
    assert _checkpoint_rows(container, sid) == 0  # old graph state removed from PostgreSQL
    done = app.process(container, sid, files)
    assert done.status == SubmissionStatus.NEEDS_REVIEW
    assert _checkpoint_rows(container, sid) > 0
    reviewed = app.submit_review(
        container,
        sid,
        groups={g.group_id: True for g in done.pending_groups()},
        flags={f.flag_id: "checked" for f in done.open_critical_flags()},
        actor="ali",
        role="reviewer",
    )
    assert reviewed.status == SubmissionStatus.DRAFT_READY, reviewed.error
