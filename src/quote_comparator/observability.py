"""Structured logging, tracing hooks and metrics.

Metrics go to a pluggable sink (the database in the running app, nothing in unit tests).
LangSmith tracing is enabled purely by environment variables (LANGSMITH_TRACING=true, LANGSMITH_API_KEY).
"""

from __future__ import annotations

import logging
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

import structlog

MetricSink = Callable[[str, float, dict[str, object]], None]
_sink: MetricSink | None = None


def configure_logging(level: str = "INFO", json_logs: bool = False) -> None:
    logging.basicConfig(format="%(message)s", stream=sys.stdout, level=level)
    renderer: Any = structlog.processors.JSONRenderer() if json_logs else structlog.dev.ConsoleRenderer(colors=False)
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            renderer,
        ],
        wrapper_class=structlog.make_filtering_bound_logger(logging.getLevelName(level)),
        cache_logger_on_first_use=False,
    )


def get_logger(name: str) -> Any:
    return structlog.get_logger(name)


def set_metric_sink(sink: MetricSink | None) -> None:
    global _sink
    _sink = sink


def record_metric(name: str, value: float, **labels: object) -> None:
    if _sink is None:
        return
    try:
        _sink(name, float(value), labels)
    except Exception:  # metrics must never break the pipeline
        get_logger(__name__).warning("metric_write_failed", metric=name)


@contextmanager
def timed(name: str, **labels: object) -> Iterator[None]:
    start = time.perf_counter()
    try:
        yield
    finally:
        record_metric(name, time.perf_counter() - start, **labels)


def bind_context(**values: object) -> None:
    structlog.contextvars.bind_contextvars(**values)


def clear_context() -> None:
    structlog.contextvars.clear_contextvars()
