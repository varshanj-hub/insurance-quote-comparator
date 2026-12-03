"""Submissions interrupted by a server restart are marked failed at startup and can be retried."""

from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from quote_comparator import application as app
from quote_comparator.api.main import create_app
from quote_comparator.bootstrap import Container, get_container
from quote_comparator.domain.models import ClientRequirements, SubmissionStatus
from quote_comparator.governance import GovernanceError
from tests.conftest import B1

REVIEWER = {"X-User": "ali", "X-Role": "reviewer"}


def _create(c: Container, files: list[tuple[str, bytes]]) -> tuple[str, list[dict[str, str]]]:
    sub, stored = app.create_submission(
        c, client_name="Client", building_name=B1, requirements=ClientRequirements(), files=files, actor="t"
    )
    return sub.submission_id, stored


def _interrupt(c: Container, sid: str) -> None:
    """Simulate a server that died mid-run: status 'processing', last saved a minute ago."""
    sub = app.get_submission(c, sid)
    c.deps.submissions.save(sub)
    with c.deps.submissions.engine.begin() as conn:  # type: ignore[attr-defined]
        from quote_comparator.adapters import db

        conn.execute(
            db.submissions.update()
            .where(db.submissions.c.submission_id == sid)
            .values(updated_at=datetime.now(UTC) - timedelta(minutes=1))
        )


# --------------------------------------------------------------------------- interrupted processing + retry
def test_interrupted_submission_is_marked_failed_then_retried(container: Container, demo_files) -> None:  # type: ignore[no-untyped-def]
    sid, _ = _create(container, demo_files[B1])  # created, but the server "died" before processing finished
    _interrupt(container, sid)

    assert app.recover_interrupted(container, datetime.now(UTC)) == [sid]
    sub = app.get_submission(container, sid)
    assert sub.status == SubmissionStatus.FAILED and sub.error == app.INTERRUPTED_ERROR
    assert app.recover_interrupted(container, datetime.now(UTC)) == []  # idempotent

    sub, files = app.retry(container, sid, actor="ali")
    assert sub.status == SubmissionStatus.PROCESSING and sub.error is None and len(files) == len(demo_files[B1])
    done = app.process(container, sid, files)
    assert done.status == SubmissionStatus.NEEDS_REVIEW
    actions = [e.action for e in container.deps.audit.events(sid)]
    assert "processing_interrupted" in actions and "retry_requested" in actions


def test_recovery_leaves_submissions_saved_after_startup_alone(container: Container, demo_files) -> None:  # type: ignore[no-untyped-def]
    started_at = datetime.now(UTC) - timedelta(seconds=5)
    sid, _ = _create(container, demo_files[B1])  # saved after "startup": still being worked on
    assert app.recover_interrupted(container, started_at) == []
    assert app.get_submission(container, sid).status == SubmissionStatus.PROCESSING


def test_retry_starts_from_scratch(container: Container, demo_files, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    from quote_comparator.services import matching

    original = matching.build_groups
    monkeypatch.setattr(matching, "build_groups", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    sid, stored = _create(container, demo_files[B1])
    assert app.process(container, sid, stored).status == SubmissionStatus.FAILED  # failed after quotes were saved

    monkeypatch.setattr(matching, "build_groups", original)
    sub, files = app.retry(container, sid, actor="ali")
    assert container.processing_graph.get_state({"configurable": {"thread_id": sid}}).values == {}  # state dropped
    assert container.deps.quotes.for_submission(sid, include_superseded=True) == []
    done = app.process(container, sid, files)
    assert done.status == SubmissionStatus.NEEDS_REVIEW, done.error
    assert len(container.deps.quotes.for_submission(sid, include_superseded=True)) == len(stored)  # no duplicates


def test_only_failed_submissions_can_be_retried(container: Container, demo_files) -> None:  # type: ignore[no-untyped-def]
    sid, stored = _create(container, demo_files[B1])
    app.process(container, sid, stored)
    with pytest.raises(GovernanceError, match="Only a failed submission"):
        app.retry(container, sid, actor="ali")


def test_retry_reports_missing_upload_files(container: Container, demo_files) -> None:  # type: ignore[no-untyped-def]
    sid, stored = _create(container, demo_files[B1])
    _interrupt(container, sid)
    app.recover_interrupted(container, datetime.now(UTC))
    Path(stored[0]["path"]).unlink()
    with pytest.raises(app.NotFoundError, match="no longer available"):
        app.retry(container, sid, actor="ali")


# --------------------------------------------------------------------------- API: startup recovery + endpoint
def test_api_startup_marks_interrupted_and_retry_endpoint_processes(container: Container, demo_files) -> None:  # type: ignore[no-untyped-def]
    sid, _ = _create(container, demo_files[B1])
    _interrupt(container, sid)
    api = create_app()
    api.dependency_overrides[get_container] = lambda: container
    with TestClient(api) as client:  # entering the client runs the startup hook
        sub = client.get(f"/submissions/{sid}").json()
        assert sub["status"] == "failed" and "server restarted" in sub["error"]

        r = client.post(f"/submissions/{sid}/retry", headers=REVIEWER)
        assert r.status_code == 202 and r.json()["status"] == "processing"
        assert client.get(f"/submissions/{sid}").json()["status"] == "needs_review"  # background task ran

        again = client.post(f"/submissions/{sid}/retry", headers=REVIEWER)
        assert again.status_code == 403 and "Only a failed submission" in again.json()["detail"]
        assert client.post("/submissions/nope/retry", headers=REVIEWER).status_code == 404


# --------------------------------------------------------------------------- UI: retry button
def test_review_page_offers_retry_for_failed_submission(monkeypatch: pytest.MonkeyPatch) -> None:
    from streamlit.testing.v1 import AppTest

    ui_dir = Path(__file__).resolve().parents[2] / "ui"
    monkeypatch.syspath_prepend(str(ui_dir))
    import api_client

    failed = {
        "submission_id": "abc123",
        "building_name": "B",
        "status": "failed",
        "error": app.INTERRUPTED_ERROR,
        "clause_groups": [],
        "flags": [],
    }
    posted: list[str] = []
    monkeypatch.setattr(api_client, "get", lambda path, **kw: [failed] if path == "/submissions" else failed)
    monkeypatch.setattr(
        api_client, "post", lambda path, json=None: posted.append(path) or {"message": "Processing restarted"}
    )
    monkeypatch.setitem(sys.modules, "api_client", api_client)

    at = AppTest.from_file(str(ui_dir / "pages" / "2_Review.py"), default_timeout=30).run()
    assert not at.exception
    assert any("server restarted" in e.value for e in at.error)
    at.button(key="retry").click().run()
    assert posted == ["/submissions/abc123/retry"]
    assert any("Processing restarted" in s.value for s in at.success)
