from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest

from quote_comparator import application as app
from quote_comparator import observability
from quote_comparator.adapters import db
from quote_comparator.bootstrap import Container, build_container
from quote_comparator.domain.models import ClauseGroup, ParsedDocument
from quote_comparator.services import ingestion, parsing
from quote_comparator.settings import Settings

B1 = "Building 1 - Al Quoz Warehouse & Showroom"


@pytest.fixture(autouse=True)
def _no_metric_sink() -> Iterator[None]:
    yield
    observability.set_metric_sink(None)


# Opt-in: run the container-based tests against a real database (e.g. PostgreSQL) instead of a temp SQLite file.
#   TEST_DATABASE_URL=postgresql+psycopg://app:pw@localhost:5432/quotes_test uv run pytest
# The database must be disposable: every table is dropped after each test.
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(data_dir=tmp_path / "data", llm_provider="offline", database_url=TEST_DATABASE_URL)


@pytest.fixture
def container(settings: Settings) -> Iterator[Container]:
    c = build_container(settings)
    engine = c.engine
    yield c
    if settings.database_url and engine is not None:
        db.metadata.drop_all(engine)  # leave the shared test database empty for the next test
        db.close_checkpointer(c.checkpointer)  # release pooled connections before dropping their tables
        c.checkpointer = None
        db.drop_checkpoint_tables(engine)
    c.close()  # release SQLite files so the temporary folder can be removed on Windows


@pytest.fixture(scope="session")
def demo_files() -> dict[str, list[tuple[str, bytes]]]:
    return app.demo_files()


@pytest.fixture(scope="session")
def b1_docs(demo_files: dict[str, list[tuple[str, bytes]]]) -> dict[str, ParsedDocument]:
    return {name: parsing.parse_pdf(data, name, ingestion.file_hash(data)) for name, data in demo_files[B1]}


class MemoryLibrary:
    def __init__(self, groups: list[ClauseGroup] | None = None) -> None:
        self._groups = list(groups or [])

    def groups(self) -> list[ClauseGroup]:
        return list(self._groups)

    def add(self, group: ClauseGroup) -> None:
        self._groups.append(group)


@pytest.fixture
def memory_library() -> MemoryLibrary:
    return MemoryLibrary()
