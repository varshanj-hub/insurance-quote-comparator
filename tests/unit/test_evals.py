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


# --------------------------------------------------------------------------- chat eval: accepted alternatives
TERROR_ITEM = {
    "question": "Which insurers cover terrorism?",
    "expect": ["not offered", "Sabotage"],
    "expect_any_of": [
        ["Falcon Crest", "Oasis Shield", "Dune Line", "does not cover terrorism"],
        ["Falcon Crest", "Oasis Shield", "Dune Line", "does not offer terrorism"],
    ],
}


@pytest.mark.parametrize(
    ("answer", "ok"),
    [
        ("Sabotage & Terrorism is covered by Falcon and Oasis; for Dune Line it is not offered.", True),  # expect
        (
            "Falcon Crest Insurance PJSC and Oasis Shield Insurance Co. cover terrorism. "
            "Dune Line General Insurance does not offer terrorism coverage.",
            True,  # one alternative set, fully matched
        ),
        ("Falcon Crest and Oasis Shield cover terrorism.", False),  # alternative only partly matched
        ("Sabotage is covered by Falcon Crest and Oasis Shield.", False),  # expect partly matched
        ("Dune Line does not cover terrorism; it is not offered.", False),  # parts of two sets do not combine
    ],
)
def test_chat_answer_must_fully_match_expect_or_one_alternative(answer: str, ok: bool) -> None:
    assert evals.answer_matches(answer, TERROR_ITEM) is ok


def test_expect_alone_still_works_and_empty_alternatives_are_rejected() -> None:
    assert evals.answer_matches("Dune Line at AED 13,280", {"expect": ["Dune Line", "13,280"]})
    assert not evals.answer_matches("Dune Line", {"expect": ["Dune Line", "13,280"]})
    for bad in ([[]], [[""]], ["Dune Line"]):
        with pytest.raises(ValueError):
            evals.answer_matches("anything", {"question": "q", "expect": ["x"], "expect_any_of": bad})


def test_chat_dataset_keeps_every_expectation() -> None:
    """Alternatives are additions: every answerable question keeps its `expect`, and no alternative is shorter."""
    import yaml

    items = yaml.safe_load(Path("evals/datasets/chat_questions.yaml").read_text("utf-8"))
    assert len(items) >= 13
    for it in items:
        if it.get("not_found"):
            assert not it.get("expect") and not it.get("expect_any_of"), it["question"]
            continue
        assert it.get("expect"), it["question"]
        sets = evals.expectation_sets(it)  # validates the alternatives
        assert all(len(s) >= len(it["expect"]) for s in sets[1:]), it["question"]


def test_extraction_eval_reports_each_layout_and_marks_both_held_out_layouts(tmp_path: Path) -> None:
    from quote_comparator.bootstrap import build_container

    c = build_container(Settings(llm_provider="offline", data_dir=tmp_path, database_url=""))
    try:
        report = evals.eval_extraction(c)
    finally:
        c.close()
    layouts = report["by_layout"]
    assert set(layouts) == {"classic", "tabular", "parts", "decline", "letter", "columns"}
    assert {name for name, v in layouts.items() if v["held_out"]} == {"letter", "columns"}
    assert sum(v["fields"] for v in layouts.values()) == report["fields_checked"]
    assert report["held_out_misses"] == []  # offline mode reads the answer key
    assert layouts["classic"]["source_located_pct"] == 100.0
