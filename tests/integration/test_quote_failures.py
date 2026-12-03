"""One bad PDF must not fail the whole submission: it is flagged and the other quotes continue."""

from __future__ import annotations

import io

import pytest
from openpyxl import load_workbook

from quote_comparator import application as app
from quote_comparator.bootstrap import Container
from quote_comparator.domain.models import ClientRequirements, SubmissionStatus
from quote_comparator.pipeline import processing
from tests.conftest import B1

REVIEWER = {"X-User": "ali", "X-Role": "reviewer"}


def _unknown_pdf(text: str = "Quotation from an insurer the offline demo model does not know") -> bytes:
    """A valid text PDF that is not one of the bundled demo quotes (the offline model cannot extract it)."""
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    pdf = canvas.Canvas(buf)
    pdf.drawString(72, 720, text)
    pdf.save()
    return buf.getvalue()


def _create(c: Container, files: list[tuple[str, bytes]]) -> tuple[str, list[dict[str, str]]]:
    sub, stored = app.create_submission(
        c, client_name="Client", building_name=B1, requirements=ClientRequirements(), files=files, actor="t"
    )
    return sub.submission_id, stored


# --------------------------------------------------------------------------- one bad PDF
def test_one_bad_pdf_is_flagged_and_the_other_quotes_continue(container: Container, demo_files) -> None:  # type: ignore[no-untyped-def]
    sid, stored = _create(container, [*demo_files[B1], ("Unknown_Insurer.pdf", _unknown_pdf())])
    sub = app.process(container, sid, stored)
    assert sub.status == SubmissionStatus.NEEDS_REVIEW, sub.error  # used to be FAILED for the whole submission
    failed = [f for f in sub.flags if f.code == processing.QUOTE_FAILED]
    assert len(failed) == 1 and failed[0].insurer == "Unknown_Insurer.pdf" and failed[0].open
    assert "could not be processed" in failed[0].message and "Offline demo mode" in failed[0].message
    assert len(container.deps.quotes.for_submission(sid)) == len(demo_files[B1])  # every good quote kept

    # the critical flag blocks approval until a broker resolves it; then the draft is built from the good quotes
    done = app.submit_review(
        container,
        sid,
        groups={g.group_id: True for g in sub.pending_groups()},
        flags={f.flag_id: "Insurer asked to resend; comparing the others" for f in sub.open_critical_flags()},
        actor="ali",
        role="reviewer",
    )
    assert done.status == SubmissionStatus.DRAFT_READY, done.error
    assert done.comparison is not None and len(done.comparison.columns) == len(demo_files[B1])  # bad PDF has none
    notes = [c.value for row in load_workbook(done.outputs["excel"])["Comparison"].iter_rows() for c in row]
    assert any(isinstance(v, str) and "Unknown_Insurer.pdf" in v and "could not be processed" in v for v in notes)


def test_branch_that_fails_after_saving_a_quote_leaves_no_orphan(
    container: Container, demo_files, monkeypatch: pytest.MonkeyPatch
) -> None:  # type: ignore[no-untyped-def]
    from quote_comparator.services import validation

    original = validation.validate_quote

    def flaky(quote, doc):  # type: ignore[no-untyped-def]
        if quote.insurer.startswith("Falcon"):
            raise RuntimeError("validator crashed")
        return original(quote, doc)

    monkeypatch.setattr(validation, "validate_quote", flaky)
    sid, stored = _create(container, demo_files[B1])
    sub = app.process(container, sid, stored)
    assert sub.status == SubmissionStatus.NEEDS_REVIEW
    assert any(f.code == processing.QUOTE_FAILED and "validator crashed" in f.message for f in sub.flags)
    insurers = {q.insurer for q in container.deps.quotes.for_submission(sid, include_superseded=True)}
    assert not any(i.startswith("Falcon") for i in insurers)  # the extracted-but-failed quote was removed


def test_submission_fails_clearly_when_no_quote_can_be_processed(container: Container) -> None:
    files = [("a.pdf", _unknown_pdf("first unknown quote")), ("b.pdf", _unknown_pdf("second unknown quote"))]
    sid, stored = _create(container, files)
    sub = app.process(container, sid, stored)
    assert sub.status == SubmissionStatus.FAILED
    assert sub.error and "None of the 2 quotes could be processed" in sub.error and "'a.pdf'" in sub.error
