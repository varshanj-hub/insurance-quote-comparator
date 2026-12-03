"""Evaluation harness: extraction accuracy, planted-issue detection, clause matching and chat quality.

The bundled synthetic specs are the answer key. In offline mode extraction reads that key directly, so its
score only proves the pipeline wiring; run with LLM_PROVIDER=gemini for a real extraction measurement.
"""

from __future__ import annotations

import json
import tempfile
from dataclasses import dataclass, field
from itertools import combinations
from pathlib import Path
from typing import Any

import yaml

from quote_comparator import application as app
from quote_comparator.adapters import db
from quote_comparator.adapters.llm import CachedModel
from quote_comparator.adapters.repositories import SqlUsageCounter
from quote_comparator.bootstrap import Container, build_container
from quote_comparator.domain.models import ExtractedQuote, ParsedDocument, SubmissionStatus
from quote_comparator.services import ingestion, parsing
from quote_comparator.settings import Settings

# Layouts never used when writing or tuning prompts. "letter" was held out first, but REPORT-2's prompt v2 fix was
# made after seeing results that included it, so "columns" (added later, never looked at for tuning) is the strict one.
HELD_OUT_LAYOUTS = {"letter", "columns"}
PLANTED = [
    ("Building 1 - Al Quoz Warehouse & Showroom", "PREMIUM_MISMATCH", "Oasis Shield"),
    ("Building 2 - Jebel Ali Logistics Hub", "DECLINED", "Marina Mutual"),
    ("Building 3 - Dubai Investments Park Factory", "REVISION", "Oasis Shield"),
    ("Building 3 - Dubai Investments Park Factory", "SI_MISMATCH", "Sandstone"),
    ("Building 4 - Business Bay Office Floors", "CURRENCY_MISMATCH", "Marina Mutual"),
    ("Building 4 - Business Bay Office Floors", "HIDDEN_TEXT", "Sandstone"),
    ("Building 1 - Al Quoz Warehouse & Showroom", "SHORT_VALIDITY", "Dune Line"),
]


@dataclass
class Score:
    correct: int = 0
    total: int = 0
    misses: list[str] = field(default_factory=list)

    def add(self, ok: bool, label: str) -> None:
        self.total += 1
        self.correct += int(ok)
        if not ok:
            self.misses.append(label)

    @property
    def pct(self) -> float:
        return round(100 * self.correct / self.total, 1) if self.total else 0.0


def _norm(v: Any) -> Any:
    if isinstance(v, float):
        return round(v, 2)
    if isinstance(v, str):
        return " ".join(v.split()).lower()
    return v


def compare_extraction(expected: ExtractedQuote, actual: ExtractedQuote, score: Score, prefix: str) -> None:
    for f in ("insurer", "status", "reference", "revision", "currency", "validity_days", "total_sum_insured"):
        score.add(_norm(getattr(expected, f)) == _norm(getattr(actual, f)), f"{prefix}:{f}")
    if expected.premium:
        for f in type(expected.premium).model_fields:
            got = getattr(actual.premium, f) if actual.premium else None
            score.add(_norm(getattr(expected.premium, f)) == _norm(got), f"{prefix}:premium.{f}")
    got_ded = {_norm(d.peril): _norm(d.term.wording) for d in actual.deductibles}
    for d in expected.deductibles:
        score.add(got_ded.get(_norm(d.peril)) == _norm(d.term.wording), f"{prefix}:deductible:{d.peril}")
    got_cl = {(c.category, _norm(c.name)): _norm(c.wording) for c in actual.clauses}
    for c in expected.clauses:
        score.add(got_cl.get((c.category, _norm(c.name))) == _norm(c.wording), f"{prefix}:{c.category}:{c.name}")


def eval_extraction(c: Container) -> dict[str, Any]:
    from importlib import resources

    root = resources.files("quote_comparator.resources.demo")
    overall, seen, held, located = Score(), Score(), Score(), Score()
    by_layout: dict[str, Score] = {}
    located_by_layout: dict[str, Score] = {}
    for item in sorted(root.joinpath("specs").iterdir(), key=lambda p: p.name):
        if not item.name.endswith(".json"):
            continue
        spec = json.loads(item.read_text("utf-8"))
        data = root.joinpath("pdfs").joinpath(spec["file_name"]).read_bytes()
        doc: ParsedDocument = parsing.parse_pdf(data, spec["file_name"], ingestion.file_hash(data))
        expected = ExtractedQuote.model_validate(spec["quote"])
        actual = c.deps.llm.extract_quote(doc)
        bucket = held if spec["layout"] in HELD_OUT_LAYOUTS else seen
        for s in (overall, bucket, by_layout.setdefault(spec["layout"], Score())):
            compare_extraction(expected, actual, s, spec["file_name"])
        if actual.status == "quoted":
            from quote_comparator.services.extraction import to_quote

            q = to_quote(actual, doc, submission_id="eval", source_file=spec["file_name"])
            refs = [d.source for d in q.deductibles] + [cl.source for cl in q.clauses]
            for r in refs:
                for s in (located, located_by_layout.setdefault(spec["layout"], Score())):
                    s.add(bool(r and r.found), spec["file_name"])
    return {
        "provider": c.deps.llm.name,
        "field_accuracy_pct": overall.pct,
        "seen_layouts_pct": seen.pct,
        "held_out_layout_pct": held.pct,
        "by_layout": {
            name: {
                "pct": sc.pct,
                "correct": sc.correct,
                "fields": sc.total,
                "held_out": name in HELD_OUT_LAYOUTS,
                "source_located_pct": located_by_layout[name].pct if name in located_by_layout else None,
            }
            for name, sc in sorted(by_layout.items())
        },
        "fields_checked": overall.total,
        "source_located_pct": located.pct,
        "misses": overall.misses[:25],
        # every miss on a held-out layout, so a poor result can be reported in full
        "held_out_misses": held.misses,
        "note": "Offline mode reads the answer key; use LLM_PROVIDER=gemini for a real extraction score."
        if c.deps.llm.name == "offline"
        else "",
    }


def _run_demo(c: Container, auto_review: bool) -> dict[str, str]:
    ids = {}
    for building, files in app.demo_files().items():
        sub, stored = app.create_submission(
            c,
            client_name=app.DEMO_CLIENT,
            building_name=building,
            requirements=app.DEMO_REQUIREMENTS.get(building, app.ClientRequirements()),
            files=files,
            actor="eval",
        )
        sub = app.process(c, sub.submission_id, stored)
        if auto_review and sub.status == SubmissionStatus.NEEDS_REVIEW:
            app.submit_review(
                c,
                sub.submission_id,
                groups={g.group_id: True for g in sub.pending_groups()},
                flags={},
                actor="eval.reviewer",
                role="reviewer",
            )
        ids[building] = sub.submission_id
    return ids


def eval_pipeline(c: Container) -> dict[str, Any]:
    ids = _run_demo(c, auto_review=False)
    caught = Score()
    for building, code, insurer in PLANTED:
        sub = app.get_submission(c, ids[building])
        ok = any(f.code == code and (f.insurer or "").startswith(insurer) for f in sub.flags)
        caught.add(ok, f"{building}: {code} ({insurer})")
    gold = (
        json.loads(Path("evals/datasets/matching_gold.json").read_text("utf-8"))
        if Path("evals/datasets/matching_gold.json").exists()
        else []
    )
    gold_pairs = {(g["category"], frozenset(p)) for g in gold for p in combinations(sorted(g["members"]), 2)}
    predicted: set[tuple[str, frozenset[str]]] = set()
    relevant: set[tuple[str, frozenset[str]]] = set()
    for sid in ids.values():
        sub = app.get_submission(c, sid)
        for g in sub.clause_groups:
            for p in combinations(sorted(g.members), 2):
                predicted.add((g.category, frozenset(p)))
        # a gold pair is only "findable" if both names occur in this submission's active quotes
        present: dict[str, set[str]] = {}
        for q in c.deps.quotes.for_submission(sid):
            for cl in q.clauses:
                present.setdefault(cl.category, set()).add(cl.name)
        relevant |= {p for p in gold_pairs if p[1] <= present.get(p[0], set())}
    precision = round(100 * len(predicted & gold_pairs) / len(predicted), 1) if predicted else 0.0
    recall = round(100 * len(predicted & relevant) / len(relevant), 1) if relevant else 0.0
    return {
        "planted_issues_caught_pct": caught.pct,
        "planted_issues": caught.total,
        "missed": caught.misses,
        "clause_match_precision_pct": precision,
        "clause_match_recall_pct": recall,
        "submission_ids": ids,
    }


def expectation_sets(item: dict[str, Any]) -> list[list[str]]:
    """`expect` plus any accepted alternatives (`expect_any_of`); the answer must contain every string of one set."""
    alternatives = item.get("expect_any_of") or []
    for alt in alternatives:
        if not isinstance(alt, list) or not alt or not all(isinstance(s, str) and s.strip() for s in alt):
            raise ValueError(f"expect_any_of entries must be non-empty lists of strings: {item.get('question')!r}")
    return [list(item.get("expect", [])), *alternatives]


def answer_matches(answer: str, item: dict[str, Any]) -> bool:
    text = answer.lower()
    return any(all(e.lower() in text for e in expected) for expected in expectation_sets(item))


def eval_chat(c: Container, ids: dict[str, str], dataset: Path) -> dict[str, Any]:
    items = yaml.safe_load(dataset.read_text("utf-8")) or []
    correct, cited = Score(), Score()
    for it in items:
        sid = ids.get(it["building"])
        if not sid:
            continue
        ans = app.ask(c, sid, it["question"])
        if it.get("not_found"):
            correct.add(ans.not_found, it["question"])
            continue
        ok = not ans.not_found and answer_matches(ans.answer, it)
        correct.add(ok, it["question"])
        cited.add(bool(ans.citations) and all(ci.valid for ci in ans.citations), it["question"])
    return {
        "answer_accuracy_pct": correct.pct,
        "questions": correct.total,
        "citations_valid_pct": cited.pct,
        "missed": correct.misses,
    }


def run_all(settings: Settings | None = None, dataset_dir: Path = Path("evals/datasets")) -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as tmp:
        base = settings or Settings()
        # Submissions go to a throw-away database, but the LLM cache and the daily call counter are the real ones:
        # reruns with an unchanged prompt and model are free, and eval calls count against MAX_LLM_CALLS_PER_DAY.
        s = base.model_copy(update={"data_dir": Path(tmp), "database_url": "", "llm_cache_dir": base.cache_dir})
        c = build_container(s)
        base.ensure_dirs()
        main_engine = db.make_engine(base.db_url)
        try:
            db.create_schema(main_engine)
            shared_usage = SqlUsageCounter(main_engine, base.max_llm_calls_per_day)
            c.usage = shared_usage
            if isinstance(c.deps.llm, CachedModel):
                c.deps.llm.consume_quota = shared_usage.consume
            used_before = shared_usage.used_today()
            report: dict[str, Any] = {"extraction": eval_extraction(c)}
            report["pipeline"] = eval_pipeline(c)
            # chat is evaluated on reviewed submissions
            reviewed = _run_demo(c, auto_review=True)
            report["chat"] = eval_chat(c, reviewed, dataset_dir / "chat_questions.yaml")
            metrics = c.metrics.summary()
            report["llm"] = {
                "provider": c.deps.llm.name,
                "calls": int(metrics.get("llm_call_seconds", {}).get("count", 0)),
                "cache_hits": int(metrics.get("llm_cache_hit", {}).get("count", 0)),
                "errors": int(metrics.get("llm_error", {}).get("count", 0)),
                "daily_quota_used": f"{shared_usage.used_today()}/{base.max_llm_calls_per_day}"
                + f" (this run: {shared_usage.used_today() - used_before})",
            }
            return report
        finally:
            c.close()  # release the SQLite files so the temporary folder can be deleted (Windows)
            main_engine.dispose()
