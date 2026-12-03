"""Composition root: builds adapters from settings and wires them into the pipeline."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from importlib import resources
from typing import Any

import yaml

from quote_comparator import observability
from quote_comparator.adapters import db
from quote_comparator.adapters.files import LocalFileStore
from quote_comparator.adapters.llm import build_language_model
from quote_comparator.adapters.repositories import (
    SqlAuditLog,
    SqlClauseLibrary,
    SqlDocumentStore,
    SqlMetrics,
    SqlQuoteRepository,
    SqlSubmissionRepository,
    SqlUsageCounter,
)
from quote_comparator.domain.models import ClauseGroup
from quote_comparator.pipeline.chat import build_chat_graph
from quote_comparator.pipeline.deps import PipelineDeps
from quote_comparator.pipeline.processing import build_processing_graph
from quote_comparator.settings import Settings, get_settings


@dataclass
class Container:
    settings: Settings
    deps: PipelineDeps
    metrics: SqlMetrics
    usage: SqlUsageCounter
    library: SqlClauseLibrary
    processing_graph: Any
    chat_graph: Any
    engine: Any = None
    checkpointer: Any = None

    def close(self) -> None:
        """Release database connections and file handles.

        Needed before deleting DATA_DIR: Windows cannot delete a SQLite file that still has an open connection.
        """
        if self.checkpointer is not None:
            db.close_checkpointer(self.checkpointer)
            self.checkpointer = None
        if self.engine is not None:
            self.engine.dispose()
            self.engine = None
        observability.set_metric_sink(None)


def load_seed_library() -> list[ClauseGroup]:
    text = resources.files("quote_comparator.resources.config").joinpath("clause_library.seed.yaml").read_text("utf-8")
    return [ClauseGroup(origin="library", **item) for item in yaml.safe_load(text) or []]


def build_container(settings: Settings | None = None) -> Container:
    settings = settings or get_settings()
    settings.ensure_dirs()
    engine = db.make_engine(settings.db_url)
    db.create_schema(engine)  # idempotent; Alembic manages the same schema in production

    metrics = SqlMetrics(engine)
    observability.set_metric_sink(metrics.record)
    usage = SqlUsageCounter(engine, settings.max_llm_calls_per_day)
    library = SqlClauseLibrary(engine)
    library.seed(load_seed_library())

    llm = build_language_model(
        settings.llm_provider,
        api_key=settings.google_api_key.get_secret_value() if settings.google_api_key else None,
        extract_model=settings.extract_model,
        chat_model=settings.chat_model,
        cache_dir=settings.cache_dir if settings.llm_cache_enabled else None,
        consume_quota=usage.consume,
    )
    deps = PipelineDeps(
        llm=llm,
        submissions=SqlSubmissionRepository(engine),
        quotes=SqlQuoteRepository(engine),
        documents=SqlDocumentStore(engine),
        library=library,
        audit=SqlAuditLog(engine),
        files=LocalFileStore(settings.data_dir / "files"),
        scenario_losses=list(settings.scenario_losses),
        ai_recommendation_enabled=settings.ai_recommendation_enabled,
    )
    checkpointer = db.make_checkpointer(settings.db_url, settings.checkpoint_path)
    return Container(
        settings=settings,
        deps=deps,
        metrics=metrics,
        usage=usage,
        library=library,
        processing_graph=build_processing_graph(deps, checkpointer),
        chat_graph=build_chat_graph(deps),
        engine=engine,
        checkpointer=checkpointer,
    )


@lru_cache
def get_container() -> Container:
    return build_container()
