"""Regression tests (pipeline/API level) for fixes found in the Windows verification and code review."""

from __future__ import annotations

import contextlib
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from quote_comparator import application as app
from quote_comparator.api.main import create_app
from quote_comparator.bootstrap import Container, build_container, get_container
from quote_comparator.domain.models import ClientRequirements, Severity, SubmissionStatus
from quote_comparator.governance import GovernanceError, User
from quote_comparator.services.ingestion import IngestionError
from quote_comparator.settings import Settings
from tests.conftest import B1

REVIEWER = User(name="ali", role="reviewer")


def _create(c: Container, files: list[tuple[str, bytes]], building: str = B1) -> tuple[str, list[dict[str, str]]]:
    sub, stored = app.create_submission(
        c, client_name="Client", building_name=building, requirements=ClientRequirements(), files=files, actor="t"
    )
    return sub.submission_id, stored


def _draft_ready(c: Container, demo_files: dict[str, list[tuple[str, bytes]]]) -> str:
    sid, stored = _create(c, demo_files[B1])
    sub = app.process(c, sid, stored)
    assert sub.status == SubmissionStatus.NEEDS_REVIEW
    sub = app.submit_review(
        c,
        sid,
        groups={g.group_id: True for g in sub.pending_groups()},
        flags={f.flag_id: "Checked with insurer" for f in sub.open_critical_flags()},
        actor="ali",
        role="reviewer",
    )
    assert sub.status == SubmissionStatus.DRAFT_READY
    return sid


def _hold_reads_until_both_threads_read(c: Container, monkeypatch: pytest.MonkeyPatch) -> None:
    """Make submission reads wait for a second concurrent reader (max 1 s), to force the lost-update interleaving
    deterministically when the use cases are not serialized."""
    barrier = threading.Barrier(2, timeout=1)
    original = c.deps.submissions.get

    def get(submission_id: str):  # type: ignore[no-untyped-def]
        sub = original(submission_id)
        with contextlib.suppress(threading.BrokenBarrierError):
            barrier.wait()
        return sub

    monkeypatch.setattr(c.deps.submissions, "get", get)


def _run_both(*calls) -> list[object]:  # type: ignore[no-untyped-def]
    results: list[object] = [None] * len(calls)

    def run(i: int) -> None:
        try:
            results[i] = calls[i]()
        except Exception as exc:
            results[i] = exc

    threads = [threading.Thread(target=run, args=(i,)) for i in range(len(calls))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return results


# --------------------------------------------------------------------------- uploads
def test_uploads_with_the_same_file_name_are_all_processed(container: Container, demo_files) -> None:  # type: ignore[no-untyped-def]
    # brokers often receive every insurer's PDF as "Quotation.pdf"; the second upload used to overwrite the first
    files = [("Quotation.pdf", data) for _, data in demo_files[B1]]
    sid, stored = _create(container, files)
    assert len({s["path"] for s in stored}) == len(files)
    app.process(container, sid, stored)
    insurers = {q.insurer for q in container.deps.quotes.for_submission(sid)}
    assert len(insurers) == len(files)


def test_upload_named_dot_dot_does_not_crash(container: Container, demo_files) -> None:  # type: ignore[no-untyped-def]
    files = [(name, data) for name, (_, data) in zip(["..", "."], demo_files[B1][:2], strict=True)]
    sid, stored = _create(container, files)  # used to try to write to the uploads directory itself -> 500
    assert all(Path(s["path"]).is_file() for s in stored)


def test_oversized_upload_is_rejected_with_400(settings: Settings) -> None:
    c = build_container(settings.model_copy(update={"max_file_mb": 1}))
    api = create_app()
    api.dependency_overrides[get_container] = lambda: c
    big = b"%PDF-" + b"0" * (3 * 1024 * 1024)
    try:
        with TestClient(api) as client:
            r = client.post(
                "/submissions",
                files=[("files", ("a.pdf", big, "application/pdf")), ("files", ("b.pdf", big[:-1], "application/pdf"))],
                data={"client_name": "C", "building_name": "B"},
            )
        assert r.status_code == 400 and "larger than 1 MB" in r.json()["detail"]
    finally:
        c.close()


# --------------------------------------------------------------------------- spreadsheet formula injection
def test_quote_wording_cannot_become_an_excel_formula(container: Container, demo_files) -> None:  # type: ignore[no-untyped-def]
    sid = _draft_ready(container, demo_files)
    quote = container.deps.quotes.for_submission(sid)[0]
    clause = quote.clauses[0]
    payload = '=HYPERLINK("http://example.invalid/","Policy wording")'
    sub = app.correct(
        container,
        sid,
        quote_id=quote.quote_id,
        kind="clause",
        item=clause.name,
        new_value=payload,
        reason="injection test",
        actor="ali",
    )
    wb = load_workbook(sub.outputs["excel"])
    hits = [c for ws in wb.worksheets for row in ws.iter_rows() for c in row if c.value == payload]
    assert hits and all(c.data_type == "s" for c in hits)
    # the intended live formulas (premium checks, overview links) are still formulas
    assert any(c.data_type == "f" for row in wb["Comparison"].iter_rows() for c in row)
    assert any(c.data_type == "f" for row in wb["Overview"].iter_rows() for c in row)


# --------------------------------------------------------------------------- races on one submission
def test_concurrent_review_and_flag_resolution_keep_both_changes(
    container: Container, demo_files, monkeypatch: pytest.MonkeyPatch
) -> None:  # type: ignore[no-untyped-def]
    sid = _draft_ready(container, demo_files)
    warning = next(f for f in app.get_submission(container, sid).flags if f.open and f.severity == Severity.WARNING)
    _hold_reads_until_both_threads_read(container, monkeypatch)
    results = _run_both(
        lambda: app.mark_reviewed(container, sid, REVIEWER),
        lambda: app.resolve_flag(
            container, sid, warning.flag_id, "Accepted by client", User(name="bob", role="reviewer")
        ),
    )
    assert not [r for r in results if isinstance(r, Exception)], results
    sub = container.deps.submissions.get(sid)
    assert sub is not None
    assert sub.status == SubmissionStatus.REVIEWED  # was lost when resolve_flag saved its stale copy
    assert next(f for f in sub.flags if f.flag_id == warning.flag_id).resolution == "Accepted by client"


def test_review_submitted_twice_at_once_resumes_the_pipeline_once(
    container: Container, demo_files, monkeypatch: pytest.MonkeyPatch
) -> None:  # type: ignore[no-untyped-def]
    sid, stored = _create(container, demo_files[B1])
    sub = app.process(container, sid, stored)
    decision = {
        "groups": {g.group_id: True for g in sub.pending_groups()},
        "flags": {f.flag_id: "Checked" for f in sub.open_critical_flags()},
        "actor": "ali",
        "role": "reviewer",
    }
    _hold_reads_until_both_threads_read(container, monkeypatch)
    results = _run_both(
        lambda: app.submit_review(container, sid, **decision),
        lambda: app.submit_review(container, sid, **decision),
    )
    assert sum(isinstance(r, GovernanceError) for r in results) == 1, results
    reviews = [e for e in container.deps.audit.events(sid) if e.action == "review_submitted"]
    assert len(reviews) == 1


# --------------------------------------------------------------------------- CLI on a non-UTF-8 pipe
def test_cli_prints_non_latin_text_when_output_is_redirected(tmp_path: Path, demo_files) -> None:  # type: ignore[no-untyped-def]
    data_dir = tmp_path / "data"
    c = build_container(Settings(data_dir=data_dir, llm_provider="offline", database_url=""))
    try:
        _create(c, demo_files[B1][:2], building="برج الخليج ✓ Tower")
    finally:
        c.close()
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
    env.update({"DATA_DIR": str(data_dir), "PYTHONIOENCODING": "cp1252"})  # what a Windows pipe gets by default
    proc = subprocess.run(
        [sys.executable, "-m", "quote_comparator", "status"], capture_output=True, env=env, timeout=120, check=False
    )
    assert proc.returncode == 0, proc.stderr.decode("utf-8", "replace")
    assert "برج الخليج ✓ Tower" in proc.stdout.decode("utf-8")


# --------------------------------------------------------------------------- MAX_PAGES guardrail
def test_max_pages_limit_is_enforced_at_upload(settings: Settings, demo_files) -> None:  # type: ignore[no-untyped-def]
    # MAX_PAGES existed in the settings but was never checked
    c = build_container(settings.model_copy(update={"max_pages": 1}))
    try:
        with pytest.raises(IngestionError, match="the limit is 1"):
            _create(c, demo_files[B1])  # Oasis Shield's quote has 2 pages
        broken = [("a.pdf", b"%PDF-1.4 not really a pdf"), demo_files[B1][0]]
        with pytest.raises(IngestionError, match="could not be opened as a PDF"):
            _create(c, broken)  # used to be accepted and fail later in the background
    finally:
        c.close()
