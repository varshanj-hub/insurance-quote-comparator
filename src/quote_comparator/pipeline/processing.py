"""Graph 1 - quote processing (LangGraph).

START -> fan-out (Send, one branch per PDF) -> [parse -> extract -> validate -(retry once)-> extract]
      -> consolidate (revisions, comparability) -> match clauses -> review (interrupt if needed) -> finalize

Nodes are thin: all business logic lives in quote_comparator.services.
"""

from __future__ import annotations

import operator
from pathlib import Path
from typing import Annotated, Any, TypedDict

from langgraph.errors import GraphBubbleUp
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, Send, interrupt

from quote_comparator import governance, observability
from quote_comparator.domain.models import (
    AuditEvent,
    Flag,
    Severity,
    Submission,
    SubmissionStatus,
    new_id,
)
from quote_comparator.pipeline.deps import PipelineDeps
from quote_comparator.services import (
    comparability,
    comparison,
    extraction,
    ingestion,
    matching,
    parsing,
    recommendation,
    validation,
)
from quote_comparator.services.rendering import excel, word

log = observability.get_logger(__name__)
MAX_EXTRACTION_ATTEMPTS = 2
QUOTE_FAILED = "QUOTE_FAILED"


def quote_failed_flag(file_name: str, exc: Exception) -> Flag:
    """Critical flag for a quote whose PDF could not be processed (blocks approval until a broker resolves it)."""
    log.warning("quote_failed", file=file_name, error=str(exc))
    observability.record_metric("quote_failed", 1)
    reason = " ".join(str(exc).split())[:300] or type(exc).__name__
    return Flag(
        code=QUOTE_FAILED,
        severity=Severity.CRITICAL,
        message=f"'{file_name}' could not be processed and is not in the comparison: {reason}",
        insurer=file_name,
    )


class SubmissionState(TypedDict, total=False):
    submission_id: str
    files: list[dict[str, str]]
    quote_ids: Annotated[list[str], operator.add]
    branch_flags: Annotated[list[dict[str, Any]], operator.add]
    needs_review: bool


class BranchState(TypedDict, total=False):
    submission_id: str
    file: dict[str, str]
    file_hash: str
    quote_id: str
    attempt: int
    feedback: str | None
    retry: bool
    quote_ids: Annotated[list[str], operator.add]
    branch_flags: Annotated[list[dict[str, Any]], operator.add]


def _sub(deps: PipelineDeps, submission_id: str) -> Submission:
    sub = deps.submissions.get(submission_id)
    if sub is None:
        raise KeyError(f"Submission {submission_id} not found")
    return sub


# =========================================================================== per-quote branch
def build_branch_graph(deps: PipelineDeps) -> Any:
    def parse(state: BranchState) -> dict[str, Any]:
        f = state["file"]
        data = Path(f["path"]).read_bytes()
        digest = ingestion.file_hash(data)
        with observability.timed("parse_seconds"):
            doc = parsing.parse_pdf(data, f["name"], digest)
        deps.documents.save(digest, doc)
        return {"file_hash": digest, "attempt": 0, "feedback": None}

    def extract(state: BranchState) -> dict[str, Any]:
        sid, digest, attempt = state["submission_id"], state["file_hash"], state.get("attempt", 0)
        doc = deps.documents.get(digest)
        assert doc is not None
        previous = deps.quotes.by_hash(digest) if attempt == 0 else None
        if previous is not None and previous.submission_id != sid:
            # identical file processed before: reuse its extraction, zero LLM calls
            quote = previous.model_copy(update={"submission_id": sid, "superseded": False})
            quote.quote_id = new_id()
            quote.source_file = state["file"]["name"]
            observability.record_metric("dedupe_hit", 1)
        else:
            with observability.timed("extract_seconds"):
                quote = extraction.extract_quote(
                    deps.llm,
                    doc,
                    submission_id=sid,
                    source_file=state["file"]["name"],
                    feedback=state.get("feedback"),
                    quote_id=state.get("quote_id"),
                )
        deps.quotes.save(quote)
        return {"quote_id": quote.quote_id, "attempt": attempt + 1}

    def validate(state: BranchState) -> dict[str, Any]:
        quote = deps.quotes.get(state["quote_id"])
        doc = deps.documents.get(state["file_hash"])
        assert quote is not None and doc is not None
        result = validation.validate_quote(quote, doc)
        if result.should_retry and state.get("attempt", 0) < MAX_EXTRACTION_ATTEMPTS:
            observability.record_metric("extraction_retry", 1)
            return {"retry": True, "feedback": "\n".join(result.retry_feedback)}
        return {
            "retry": False,
            "quote_ids": [quote.quote_id],
            "branch_flags": [f.model_dump(mode="json") for f in result.flags],
        }

    g = StateGraph(BranchState)
    g.add_node("parse", parse)
    g.add_node("extract", extract)
    g.add_node("validate", validate)
    g.add_edge(START, "parse")
    g.add_edge("parse", "extract")
    g.add_edge("extract", "validate")
    g.add_conditional_edges("validate", lambda s: "extract" if s.get("retry") else END, ["extract", END])
    return g.compile()


# =========================================================================== finalize (also used after corrections)
def render_outputs(deps: PipelineDeps, sub: Submission) -> Submission:
    quotes = deps.quotes.for_submission(sub.submission_id, include_superseded=True)
    base = f"outputs/{sub.submission_id}"
    xlsx = excel.render(sub, quotes, Path(deps.files.path(f"{base}/Quote_Comparison.xlsx")))
    docx = word.render(sub, Path(deps.files.path(f"{base}/Quote_Summary.docx")))
    sub.outputs = {"excel": str(xlsx), "word": str(docx)}
    return sub


def finalize(deps: PipelineDeps, submission_id: str) -> Submission:
    sub = _sub(deps, submission_id)
    quotes = deps.quotes.for_submission(submission_id, include_superseded=True)
    matrix = comparison.build(quotes, sub.clause_groups, sub.flags, deps.scenario_losses)
    snaps = comparison.snapshots(quotes, matrix, sub.flags)
    rec = None
    if deps.ai_recommendation_enabled and any(not s.declined for s in snaps):
        with observability.timed("recommend_seconds"):
            rec = recommendation.recommend(deps.llm, snaps, matrix, sub.requirements)
        sub.flags = [f for f in sub.flags if f.code != "UNVERIFIED_FIGURES"]
        if rec.unverified_figures:
            sub.flags.append(
                Flag(
                    code="UNVERIFIED_FIGURES",
                    severity=Severity.WARNING,
                    message="AI narrative contains figures not found in the verified data: "
                    + ", ".join(rec.unverified_figures),
                )
            )
            matrix = comparison.build(quotes, sub.clause_groups, sub.flags, deps.scenario_losses)
    sub.comparison, sub.snapshots, sub.recommendation = matrix, snaps, rec
    sub.status = SubmissionStatus.DRAFT_READY
    sub.reviewed_by = sub.approved_by = None
    sub = render_outputs(deps, sub)
    deps.submissions.save(sub)
    observability.record_metric("open_flags", sum(1 for f in sub.flags if f.open), submission=submission_id)
    return sub


# =========================================================================== main graph
def build_processing_graph(deps: PipelineDeps, checkpointer: Any) -> Any:
    branch = build_branch_graph(deps)

    def fan_out(state: SubmissionState) -> list[Send]:
        return [
            Send("quote_branch", {"submission_id": state["submission_id"], "file": f, "attempt": 0})
            for f in state["files"]
        ]

    def quote_branch(state: BranchState) -> dict[str, Any]:
        # run the per-quote subgraph and hand back only its results (parallel branches must not
        # write shared keys such as submission_id)
        try:
            out = branch.invoke(state, {"recursion_limit": 20})
        except GraphBubbleUp:
            raise  # LangGraph control flow, not an error
        except Exception as exc:
            # one bad PDF (unreadable, LLM error, quota) must not sink the other quotes: record it and go on
            return {"branch_flags": [quote_failed_flag(state["file"]["name"], exc).model_dump(mode="json")]}
        return {"quote_ids": out.get("quote_ids", []), "branch_flags": out.get("branch_flags", [])}

    def consolidate(state: SubmissionState) -> dict[str, Any]:
        sub = _sub(deps, state["submission_id"])
        ids = set(state.get("quote_ids", []))
        failed = [Flag.model_validate(f) for f in state.get("branch_flags", []) if f["code"] == QUOTE_FAILED]
        if not ids:
            raise RuntimeError(
                f"None of the {len(state.get('files', []))} quotes could be processed. "
                + " ".join(f.message for f in failed)
            )
        # quotes saved by a branch that later failed (or by an earlier attempt) are not part of this run
        deps.quotes.delete_for_submission(sub.submission_id, keep=ids)
        quotes = [
            q for q in deps.quotes.for_submission(sub.submission_id, include_superseded=True) if q.quote_id in ids
        ]
        quotes, revision_flags = comparability.apply_revisions(quotes)
        for q in quotes:
            deps.quotes.save(q)
        flags = [Flag.model_validate(f) for f in state.get("branch_flags", [])]
        sub.flags = flags + revision_flags + comparability.check(quotes)
        deps.submissions.save(sub)
        return {}

    def match(state: SubmissionState) -> dict[str, Any]:
        sub = _sub(deps, state["submission_id"])
        quotes = deps.quotes.for_submission(sub.submission_id)
        sub.clause_groups = matching.build_groups(quotes, deps.library, deps.llm)
        deps.submissions.save(sub)
        needs = bool(sub.pending_groups() or sub.open_critical_flags())
        return {"needs_review": needs}

    def review(state: SubmissionState) -> dict[str, Any]:
        if not state.get("needs_review"):
            return {}
        sub = _sub(deps, state["submission_id"])
        if sub.status != SubmissionStatus.NEEDS_REVIEW:
            sub.status = SubmissionStatus.NEEDS_REVIEW
            deps.submissions.save(sub)
        decision: dict[str, Any] = interrupt(
            {
                "submission_id": sub.submission_id,
                "pending_groups": [g.model_dump(mode="json") for g in sub.pending_groups()],
                "open_critical_flags": [f.model_dump(mode="json") for f in sub.open_critical_flags()],
            }
        )
        sub = _sub(deps, state["submission_id"])
        user = governance.User(name=decision.get("actor", "unknown"), role=decision.get("role", "reviewer"))
        group_decisions = {k: bool(v) for k, v in decision.get("groups", {}).items()}
        sub.clause_groups = matching.apply_decisions(sub.clause_groups, group_decisions, deps.library)
        for flag_id, text in decision.get("flags", {}).items():
            if text:
                sub = governance.resolve_flag(sub, flag_id, text, user)
        sub.status = SubmissionStatus.PROCESSING
        deps.submissions.save(sub)
        deps.audit.record(
            AuditEvent(
                submission_id=sub.submission_id,
                actor=user.name,
                action="review_submitted",
                detail={"groups": group_decisions, "flags": decision.get("flags", {})},
            )
        )
        return {"needs_review": False}

    def finalize_node(state: SubmissionState) -> dict[str, Any]:
        finalize(deps, state["submission_id"])
        return {}

    g = StateGraph(SubmissionState)
    g.add_node("quote_branch", quote_branch)
    g.add_node("consolidate", consolidate)
    g.add_node("match", match)
    g.add_node("review", review)
    g.add_node("finalize", finalize_node)
    g.add_conditional_edges(START, fan_out, ["quote_branch"])
    g.add_edge("quote_branch", "consolidate")
    g.add_edge("consolidate", "match")
    g.add_edge("match", "review")
    g.add_edge("review", "finalize")
    g.add_edge("finalize", END)
    return g.compile(checkpointer=checkpointer)


# =========================================================================== runners
def _config(submission_id: str) -> dict[str, Any]:
    return {"configurable": {"thread_id": submission_id}, "recursion_limit": 50}


def _mark_failed(deps: PipelineDeps, submission_id: str, exc: Exception) -> None:
    log.error("pipeline_failed", submission_id=submission_id, error=str(exc))
    sub = deps.submissions.get(submission_id)
    if sub:
        sub.status = SubmissionStatus.FAILED
        sub.error = str(exc)[:500]
        deps.submissions.save(sub)
    deps.audit.record(
        AuditEvent(submission_id=submission_id, actor="system", action="pipeline_failed", detail={"error": str(exc)})
    )
    observability.record_metric("pipeline_failed", 1)


def run(graph: Any, deps: PipelineDeps, submission_id: str, files: list[dict[str, str]]) -> Submission:
    """Process a new submission. Stops early (status needs_review) if broker input is required."""
    observability.bind_context(submission_id=submission_id)
    try:
        with observability.timed("pipeline_seconds", stage="initial"):
            graph.invoke({"submission_id": submission_id, "files": files}, _config(submission_id))
    except Exception as exc:  # any failure is recorded, never silently lost
        _mark_failed(deps, submission_id, exc)
    finally:
        observability.clear_context()
    return _sub(deps, submission_id)


def discard_checkpoint(graph: Any, submission_id: str) -> None:
    """Forget a submission's saved graph state so it can be processed again from the start."""
    checkpointer = getattr(graph, "checkpointer", None)
    if checkpointer is not None and hasattr(checkpointer, "delete_thread"):
        checkpointer.delete_thread(submission_id)


def resume(graph: Any, deps: PipelineDeps, submission_id: str, decision: dict[str, Any]) -> Submission:
    """Resume a paused submission with the broker's review decisions."""
    observability.bind_context(submission_id=submission_id)
    try:
        with observability.timed("pipeline_seconds", stage="resume"):
            graph.invoke(Command(resume=decision), _config(submission_id))
    except Exception as exc:
        _mark_failed(deps, submission_id, exc)
    finally:
        observability.clear_context()
    return _sub(deps, submission_id)
