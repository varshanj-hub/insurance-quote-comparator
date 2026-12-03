"""`qc eval` uses a throw-away database but the real LLM cache and the shared daily LLM call cap."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from quote_comparator import evals
from quote_comparator.adapters import db
from quote_comparator.adapters.repositories import SqlUsageCounter
from quote_comparator.bootstrap import Container
from quote_comparator.settings import Settings


def _only(monkeypatch: pytest.MonkeyPatch, fn: Any) -> None:
    """Replace the eval stages: `fn` runs as the extraction stage, the rest do nothing."""
    monkeypatch.setattr(evals, "eval_extraction", fn)
    for name in ("eval_pipeline", "eval_chat"):
        monkeypatch.setattr(evals, name, lambda *a, **k: {})
    monkeypatch.setattr(evals, "_run_demo", lambda *a, **k: {})


def test_eval_keeps_llm_results_in_the_persistent_cache(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def call_llm(c: Container) -> dict[str, Any]:
        c.deps.llm.suggest_matches({"A": ["Debris Removal"], "B": ["Removal of Debris"]}, "extension")
        return {}

    _only(monkeypatch, call_llm)
    base = Settings(llm_provider="offline", data_dir=tmp_path)
    evals.run_all(base)
    assert list((tmp_path / "llm_cache").rglob("*.json"))  # used to vanish with the temporary folder
    report = evals.run_all(base)
    assert report["llm"]["cache_hits"] == 1 and report["llm"]["calls"] == 0  # the rerun is free


def test_eval_counts_against_the_shared_daily_cap(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    base = Settings(llm_provider="offline", data_dir=tmp_path, max_llm_calls_per_day=2)
    base.ensure_dirs()
    engine = db.make_engine(base.db_url)
    db.create_schema(engine)
    used = SqlUsageCounter(engine, 2)
    used.consume()
    seen: dict[str, Any] = {}

    def spend(c: Container) -> dict[str, Any]:
        quota = c.deps.llm.consume_quota  # type: ignore[attr-defined]
        quota()  # the 2nd call of the day: allowed
        with pytest.raises(RuntimeError, match="Daily LLM call limit"):
            quota()  # the eval used to get a fresh allowance in its own temporary database
        seen["ok"] = True
        return {}

    _only(monkeypatch, spend)
    report = evals.run_all(base)
    assert seen["ok"] and used.used_today() == 2
    assert report["llm"]["daily_quota_used"].startswith("2/2")
    engine.dispose()
