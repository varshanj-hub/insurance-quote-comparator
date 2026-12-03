"""SQLAlchemy tables (relational keys + JSON documents) and the LangGraph checkpointer."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from langgraph.checkpoint.sqlite import SqliteSaver
from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    Float,
    Integer,
    MetaData,
    String,
    Table,
    create_engine,
    event,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Engine

metadata = MetaData()
JSONDoc = JSON().with_variant(JSONB(), "postgresql")


def _now() -> datetime:
    return datetime.now(UTC)


submissions = Table(
    "submissions",
    metadata,
    Column("submission_id", String(32), primary_key=True),
    Column("client_name", String(200), index=True, nullable=False),
    Column("building_name", String(200), nullable=False),
    Column("status", String(32), index=True, nullable=False),
    Column("data", JSONDoc, nullable=False),
    Column("created_at", DateTime(timezone=True), default=_now),
    Column("updated_at", DateTime(timezone=True), default=_now, onupdate=_now),
)

quotes = Table(
    "quotes",
    metadata,
    Column("quote_id", String(32), primary_key=True),
    Column("submission_id", String(32), index=True, nullable=False),
    Column("insurer", String(200), index=True, nullable=False),
    Column("file_hash", String(64), index=True, nullable=False),
    Column("superseded", Boolean, default=False, nullable=False),
    Column("gross_premium", Float, nullable=True),
    Column("data", JSONDoc, nullable=False),
    Column("created_at", DateTime(timezone=True), default=_now),
)

documents = Table(
    "documents",
    metadata,
    Column("file_hash", String(64), primary_key=True),
    Column("data", JSONDoc, nullable=False),
)

clause_library = Table(
    "clause_library",
    metadata,
    Column("group_id", String(32), primary_key=True),
    Column("category", String(32), nullable=False),
    Column("canonical_name", String(300), nullable=False),
    Column("data", JSONDoc, nullable=False),
)

audit_events = Table(
    "audit_events",
    metadata,
    Column("event_id", String(32), primary_key=True),
    Column("submission_id", String(32), index=True, nullable=True),
    Column("actor", String(100), nullable=False),
    Column("action", String(100), nullable=False),
    Column("detail", JSONDoc, nullable=False),
    Column("at", DateTime(timezone=True), default=_now),
)

metrics = Table(
    "metrics",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("name", String(100), index=True, nullable=False),
    Column("value", Float, nullable=False),
    Column("labels", JSONDoc, nullable=False),
    Column("at", DateTime(timezone=True), default=_now),
)

llm_usage = Table(
    "llm_usage",
    metadata,
    Column("day", String(10), primary_key=True),
    Column("calls", Integer, nullable=False, default=0),
)


SQLITE_BUSY_TIMEOUT_S = 30


def _sqlite_pragmas(dbapi_conn: sqlite3.Connection, _record: object = None) -> None:
    """WAL lets readers work while the background pipeline writes; busy_timeout makes concurrent writers wait
    instead of failing with 'database is locked'."""
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA journal_mode=WAL")
    cur.execute(f"PRAGMA busy_timeout={SQLITE_BUSY_TIMEOUT_S * 1000}")
    cur.close()


def make_engine(url: str) -> Engine:
    if url.startswith("sqlite"):
        Path(url.split("///", 1)[-1]).parent.mkdir(parents=True, exist_ok=True)
        engine = create_engine(
            url, connect_args={"check_same_thread": False, "timeout": SQLITE_BUSY_TIMEOUT_S}, future=True
        )
        event.listen(engine, "connect", _sqlite_pragmas)
        return engine
    return create_engine(url, pool_pre_ping=True, future=True)


def create_schema(engine: Engine) -> None:
    """Dev/test convenience. Production uses Alembic migrations (same tables)."""
    metadata.create_all(engine)


def make_checkpointer(path: Path) -> SqliteSaver:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=False, timeout=SQLITE_BUSY_TIMEOUT_S)
    _sqlite_pragmas(conn)
    return SqliteSaver(conn)


def close_checkpointer(checkpointer: SqliteSaver) -> None:
    checkpointer.conn.close()
