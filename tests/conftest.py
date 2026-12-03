from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from quote_comparator import application as app
from quote_comparator import observability
from quote_comparator.bootstrap import Container, build_container
from quote_comparator.domain.models import ClauseGroup, ParsedDocument
from quote_comparator.services import ingestion, parsing
from quote_comparator.settings import Settings

B1 = "Building 1 - Al Quoz Warehouse & Showroom"


@pytest.fixture(autouse=True)
def _no_metric_sink() -> Iterator[None]:
    yield
    observability.set_metric_sink(None)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(data_dir=tmp_path / "data", llm_provider="offline", database_url="")


@pytest.fixture
def container(settings: Settings) -> Iterator[Container]:
    c = build_container(settings)
    yield c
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
