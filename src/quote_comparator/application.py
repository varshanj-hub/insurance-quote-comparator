"""Application use cases shared by the API and the CLI (thin, transport-agnostic)."""

from __future__ import annotations

import functools
import threading
from collections.abc import Callable
from datetime import datetime
from importlib import resources
from pathlib import Path
from typing import Any, Concatenate, Literal, ParamSpec, TypeVar

from quote_comparator import governance, observability
from quote_comparator.bootstrap import Container
from quote_comparator.domain.models import (
    AuditEvent,
    ChatAnswer,
    ClientRequirements,
    Submission,
    SubmissionStatus,
)
from quote_comparator.pipeline import chat as chat_graph
from quote_comparator.pipeline import processing
from quote_comparator.services import chat, ingestion, portfolio, validation


class NotFoundError(KeyError):
    pass


class PipelineDisabledError(RuntimeError):
    pass


# --------------------------------------------------------------------------- per-submission serialization
# Use cases below read the whole submission, change it and save it back. Without a lock, two requests on the same
# submission (or a request racing the background pipeline) silently overwrite each other's changes, e.g. an
# approval saved over a correction that should have forced a new review. One lock per submission id; this covers
# a single API process (multiple workers would need a database row lock).
_locks: dict[str, threading.RLock] = {}
_locks_guard = threading.Lock()
P = ParamSpec("P")
R = TypeVar("R")


def submission_lock(submission_id: str) -> threading.RLock:
    with _locks_guard:
        return _locks.setdefault(submission_id, threading.RLock())


def _serialized(fn: Callable[Concatenate[Container, str, P], R]) -> Callable[Concatenate[Container, str, P], R]:
    @functools.wraps(fn)
    def wrapper(c: Container, submission_id: str, /, *args: P.args, **kwargs: P.kwargs) -> R:
        with submission_lock(submission_id):
            return fn(c, submission_id, *args, **kwargs)

    return wrapper


def get_submission(c: Container, submission_id: str) -> Submission:
    sub = c.deps.submissions.get(submission_id)
    if sub is None:
        raise NotFoundError(f"Submission {submission_id} not found")
    return sub


def create_submission(
    c: Container,
    *,
    client_name: str,
    building_name: str,
    requirements: ClientRequirements,
    files: list[tuple[str, bytes]],
    actor: str,
) -> tuple[Submission, list[dict[str, str]]]:
    """Validate and store the upload. Returns the submission and the stored file list for processing."""
    if not c.settings.pipeline_enabled:
        raise PipelineDisabledError("Processing is switched off (PIPELINE_ENABLED=false).")
    s = c.settings
    ingestion.check_upload(
        files, max_mb=s.max_file_mb, min_files=s.min_quotes, max_files=s.max_quotes, max_pages=s.max_pages
    )
    sub = Submission(client_name=client_name.strip(), building_name=building_name.strip(), requirements=requirements)
    stored = []
    for index, (name, data) in enumerate(files, start=1):
        path = c.deps.files.put(f"uploads/{sub.submission_id}/{storage_name(index, name)}", data)
        stored.append({"name": name, "path": path})
    sub.uploads = stored
    c.deps.submissions.save(sub)
    c.deps.audit.record(
        AuditEvent(
            submission_id=sub.submission_id,
            actor=actor,
            action="submission_created",
            detail={"files": [n for n, _ in files], "requirements": requirements.model_dump()},
        )
    )
    observability.record_metric("submission_created", 1)
    return sub, stored


def storage_name(index: int, name: str) -> str:
    """Safe, unique file name for an upload.

    The index prefix keeps two uploads with the same name (e.g. two insurers' "Quotation.pdf") from overwriting
    each other, and means the name can never be "." / "..", a Windows device name (NUL, CON) or end in a dot.
    """
    safe = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in name.replace("\\", "/").split("/")[-1])
    safe = safe.strip(".")[:120].rstrip(".") or "quote.pdf"
    return f"{index:02d}_{safe}"


@_serialized
def process(c: Container, submission_id: str, files: list[dict[str, str]]) -> Submission:
    return processing.run(c.processing_graph, c.deps, submission_id, files)


INTERRUPTED_ERROR = (
    "Processing was interrupted because the server restarted before it finished. "
    "Use Retry to process the uploaded files again."
)


def recover_interrupted(c: Container, started_at: datetime) -> list[str]:
    """Mark submissions left in 'processing' by an earlier server run as failed, so they can be retried.

    Processing runs inside the API process, so a submission still 'processing' that was last saved before this
    process started has nobody working on it any more. Returns the ids that were marked.
    """
    marked = []
    for stale in c.deps.submissions.in_status_since(SubmissionStatus.PROCESSING.value, started_at):
        with submission_lock(stale.submission_id):
            sub = get_submission(c, stale.submission_id)
            if sub.status != SubmissionStatus.PROCESSING:
                continue
            sub.status, sub.error = SubmissionStatus.FAILED, INTERRUPTED_ERROR
            c.deps.submissions.save(sub)
            c.deps.audit.record(
                AuditEvent(submission_id=sub.submission_id, actor="system", action="processing_interrupted")
            )
            marked.append(sub.submission_id)
    if marked:
        observability.record_metric("processing_interrupted", len(marked))
    return marked


def _stored_uploads(c: Container, sub: Submission) -> list[dict[str, str]]:
    if sub.uploads:
        files = sub.uploads
    else:  # submissions created before uploads were recorded: read the upload folder ("NN_name.pdf")
        folder = Path(c.deps.files.path(f"uploads/{sub.submission_id}/x")).parent
        paths = sorted(folder.glob("*")) if folder.is_dir() else []
        files = [{"name": p.name.split("_", 1)[-1], "path": str(p)} for p in paths]
    if not files or not all(Path(f["path"]).is_file() for f in files):
        raise NotFoundError("The uploaded files for this submission are no longer available. Please upload again.")
    return files


@_serialized
def retry(c: Container, submission_id: str, *, actor: str) -> tuple[Submission, list[dict[str, str]]]:
    """Reset a failed submission and return the stored files to process again (from the start)."""
    if not c.settings.pipeline_enabled:
        raise PipelineDisabledError("Processing is switched off (PIPELINE_ENABLED=false).")
    sub = get_submission(c, submission_id)
    if sub.status != SubmissionStatus.FAILED:
        raise governance.GovernanceError(f"Only a failed submission can be retried (status is '{sub.status.value}').")
    files = _stored_uploads(c, sub)
    processing.discard_checkpoint(c.processing_graph, submission_id)
    c.deps.quotes.delete_for_submission(submission_id)
    fresh = Submission(
        submission_id=sub.submission_id,
        client_name=sub.client_name,
        building_name=sub.building_name,
        requirements=sub.requirements,
        uploads=files,
        created_at=sub.created_at,
    )
    c.deps.submissions.save(fresh)
    c.deps.audit.record(
        AuditEvent(
            submission_id=submission_id, actor=actor, action="retry_requested", detail={"previous_error": sub.error}
        )
    )
    return fresh, files


@_serialized
def submit_review(
    c: Container, submission_id: str, *, groups: dict[str, bool], flags: dict[str, str], actor: str, role: str
) -> Submission:
    sub = get_submission(c, submission_id)
    if sub.status != SubmissionStatus.NEEDS_REVIEW:
        raise governance.GovernanceError(f"Submission is not waiting for review (status '{sub.status.value}').")
    decision = {"groups": groups, "flags": flags, "actor": actor, "role": role}
    return processing.resume(c.processing_graph, c.deps, submission_id, decision)


@_serialized
def resolve_flag(c: Container, submission_id: str, flag_id: str, resolution: str, user: governance.User) -> Submission:
    sub = governance.resolve_flag(get_submission(c, submission_id), flag_id, resolution, user)
    c.deps.submissions.save(sub)
    c.deps.audit.record(
        AuditEvent(
            submission_id=submission_id,
            actor=user.name,
            action="flag_resolved",
            detail={"flag_id": flag_id, "resolution": resolution},
        )
    )
    if sub.status in (SubmissionStatus.DRAFT_READY, SubmissionStatus.REVIEWED):
        sub = processing.render_outputs(c.deps, sub)
        c.deps.submissions.save(sub)
    return sub


@_serialized
def mark_reviewed(c: Container, submission_id: str, user: governance.User) -> Submission:
    sub = governance.mark_reviewed(get_submission(c, submission_id), user)
    sub = processing.render_outputs(c.deps, sub)
    c.deps.submissions.save(sub)
    c.deps.audit.record(AuditEvent(submission_id=submission_id, actor=user.name, action="marked_reviewed"))
    return sub


@_serialized
def approve(c: Container, submission_id: str, user: governance.User) -> Submission:
    sub = governance.approve(get_submission(c, submission_id), user)
    sub = processing.render_outputs(c.deps, sub)  # re-render without the DRAFT marking
    c.deps.submissions.save(sub)
    c.deps.audit.record(AuditEvent(submission_id=submission_id, actor=user.name, action="approved"))
    return sub


CorrectionKind = Literal["deductible", "clause", "premium"]


@_serialized
def correct(
    c: Container,
    submission_id: str,
    *,
    quote_id: str,
    kind: CorrectionKind,
    item: str,
    new_value: str,
    reason: str,
    actor: str,
) -> Submission:
    """Staff correction of one extracted value. Logged, re-validated, then outputs are rebuilt (re-review needed)."""
    sub = get_submission(c, submission_id)
    quote = c.deps.quotes.get(quote_id)
    if quote is None or quote.submission_id != submission_id:
        raise NotFoundError(f"Quote {quote_id} not found in submission {submission_id}")
    if not reason.strip():
        raise ValueError("A reason is required for every correction.")
    old: Any = None
    if kind == "premium":
        if quote.premium is None or not hasattr(quote.premium, item):
            raise ValueError(f"Unknown premium field '{item}'")
        old = getattr(quote.premium, item)
        setattr(quote.premium, item, float(new_value.replace(",", "")))
    elif kind == "deductible":
        target = next((d for d in quote.deductibles if d.peril.lower() == item.lower()), None)
        if target is None:
            raise NotFoundError(f"Deductible '{item}' not found")
        old, target.term.wording = target.term.wording, new_value
    else:
        clause = next((cl for cl in quote.clauses if cl.name.lower() == item.lower()), None)
        if clause is None:
            raise NotFoundError(f"Clause '{item}' not found")
        old, clause.wording = clause.wording, new_value
    c.deps.quotes.save(quote)

    doc = c.deps.documents.get(quote.file_hash)
    if doc is not None:
        result = validation.validate_quote(quote, doc)
        new_codes = {f.code for f in result.flags}
        kept = [f for f in sub.flags if not (f.quote_id == quote_id and f.open and f.code not in new_codes)]
        existing = {(f.quote_id, f.code) for f in kept}
        sub.flags = kept + [f for f in result.flags if (f.quote_id, f.code) not in existing]
        c.deps.submissions.save(sub)
    c.deps.audit.record(
        AuditEvent(
            submission_id=submission_id,
            actor=actor,
            action="value_corrected",
            detail={
                "quote_id": quote_id,
                "kind": kind,
                "item": item,
                "old": old,
                "new": new_value,
                "reason": reason,
            },
        )
    )
    observability.record_metric("staff_correction", 1, kind=kind)
    return processing.finalize(c.deps, submission_id)


def ask(c: Container, submission_id: str, question: str) -> ChatAnswer:
    get_submission(c, submission_id)
    return chat_graph.ask(c.chat_graph, submission_id, question)


def verify(c: Container, submission_id: str, quote_id: str, item: str) -> dict[str, object]:
    quote = c.deps.quotes.get(quote_id)
    if quote is None or quote.submission_id != submission_id:
        raise NotFoundError(f"Quote {quote_id} not found in submission {submission_id}")
    doc = c.deps.documents.get(quote.file_hash)
    if doc is None:
        raise NotFoundError("Source document not available")
    return chat.verify_item(quote, doc, item)


def client_portfolio(c: Container, client_name: str) -> portfolio.Portfolio:
    return portfolio.build(client_name, c.deps.submissions.list(client_name))


def ops_summary(c: Container) -> dict[str, object]:
    subs = c.deps.submissions.list()
    by_status: dict[str, int] = {}
    for s in subs:
        by_status[s.status.value] = by_status.get(s.status.value, 0) + 1
    return {
        "provider": c.deps.llm.name,
        "llm_calls_today": c.usage.used_today(),
        "llm_daily_limit": c.settings.max_llm_calls_per_day,
        "submissions_by_status": by_status,
        "metrics": c.metrics.summary(),
    }


# ---------------------------------------------------------------- demo data
DEMO_REQUIREMENTS = {
    "Building 1 - Al Quoz Warehouse & Showroom": ClientRequirements(
        budget_max=21_000,
        must_have=["Terrorism"],
        max_aop_deductible=10_000,
        financed=True,
        notes="Client holds high-value seasonal stock.",
    ),
    "Building 2 - Jebel Ali Logistics Hub": ClientRequirements(budget_max=45_000, must_have=["Terrorism"]),
    "Building 3 - Dubai Investments Park Factory": ClientRequirements(budget_max=30_000),
    "Building 4 - Business Bay Office Floors": ClientRequirements(budget_max=12_000, financed=True),
}


def demo_files() -> dict[str, list[tuple[str, bytes]]]:
    """Bundled synthetic quotes grouped by building name."""
    import json

    specs_dir = resources.files("quote_comparator.resources.demo").joinpath("specs")
    pdfs_dir = resources.files("quote_comparator.resources.demo").joinpath("pdfs")
    grouped: dict[str, list[tuple[str, bytes]]] = {}
    for item in sorted(specs_dir.iterdir(), key=lambda p: p.name):
        if not item.name.endswith(".json"):
            continue
        spec = json.loads(item.read_text("utf-8"))
        data = pdfs_dir.joinpath(spec["file_name"]).read_bytes()
        grouped.setdefault(spec["building"], []).append((spec["file_name"], data))
    return grouped


DEMO_CLIENT = "Al Noor Trading & Logistics LLC"
