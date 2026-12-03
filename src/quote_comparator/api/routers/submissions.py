from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import ValidationError

from quote_comparator import application as app
from quote_comparator.api.deps import ContainerDep, UserDep
from quote_comparator.api.schemas import Accepted, CorrectionRequest, SubmissionSummary
from quote_comparator.domain.models import ClientRequirements, Quote, Submission

router = APIRouter(prefix="/submissions", tags=["submissions"])

MEDIA = {
    "excel": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsx"),
    "word": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", "docx"),
}


def summarize(s: Submission) -> SubmissionSummary:
    return SubmissionSummary(
        submission_id=s.submission_id,
        client_name=s.client_name,
        building_name=s.building_name,
        status=s.status.value,
        open_flags=sum(1 for f in s.flags if f.open),
        pending_matches=len(s.pending_groups()),
        recommended=s.recommendation.recommended_insurer if s.recommendation else None,
        error=s.error,
    )


@router.post("", status_code=202, response_model=Accepted)
async def create_submission(
    c: ContainerDep,
    user: UserDep,
    background: BackgroundTasks,
    client_name: Annotated[str, Form(min_length=1)],
    building_name: Annotated[str, Form(min_length=1)],
    files: Annotated[list[UploadFile], File(description="2-6 quotation PDFs")],
    requirements: Annotated[str, Form(description="ClientRequirements as JSON")] = "{}",
) -> Accepted:
    try:
        reqs = ClientRequirements.model_validate(json.loads(requirements or "{}"))
    except (json.JSONDecodeError, ValidationError) as exc:
        raise HTTPException(status_code=400, detail=f"Invalid requirements JSON: {exc}") from exc
    # read at most one byte past the size limit: enough for the size check, without loading a huge upload
    limit = c.settings.max_file_mb * 1024 * 1024 + 1
    payload = [(f.filename or "quote.pdf", await f.read(limit)) for f in files]
    sub, stored = app.create_submission(
        c,
        client_name=client_name,
        building_name=building_name,
        requirements=reqs,
        files=payload,
        actor=user.name,
    )
    background.add_task(app.process, c, sub.submission_id, stored)
    return Accepted(submission_id=sub.submission_id, status=sub.status.value, message="Processing started")


@router.post("/{submission_id}/retry", status_code=202, response_model=Accepted)
def retry(c: ContainerDep, user: UserDep, background: BackgroundTasks, submission_id: str) -> Accepted:
    """Process a failed submission again from its stored uploads (e.g. after an interrupted run)."""
    sub, files = app.retry(c, submission_id, actor=user.name)
    background.add_task(app.process, c, sub.submission_id, files)
    return Accepted(submission_id=sub.submission_id, status=sub.status.value, message="Processing restarted")


@router.get("", response_model=list[SubmissionSummary])
def list_submissions(c: ContainerDep, client_name: str | None = None) -> list[SubmissionSummary]:
    return [summarize(s) for s in c.deps.submissions.list(client_name)]


@router.get("/{submission_id}", response_model=Submission)
def get_submission(c: ContainerDep, submission_id: str) -> Submission:
    return app.get_submission(c, submission_id)


@router.get("/{submission_id}/quotes", response_model=list[Quote])
def get_quotes(c: ContainerDep, submission_id: str, include_superseded: bool = False) -> list[Quote]:
    app.get_submission(c, submission_id)
    return c.deps.quotes.for_submission(submission_id, include_superseded)


@router.post("/{submission_id}/corrections", response_model=SubmissionSummary)
def correct(c: ContainerDep, user: UserDep, submission_id: str, body: CorrectionRequest) -> SubmissionSummary:
    sub = app.correct(
        c,
        submission_id,
        quote_id=body.quote_id,
        kind=body.kind,
        item=body.item,
        new_value=body.new_value,
        reason=body.reason,
        actor=user.name,
    )
    return summarize(sub)


@router.get("/{submission_id}/files/{kind}")
def download(c: ContainerDep, submission_id: str, kind: str) -> FileResponse:
    if kind not in MEDIA:
        raise HTTPException(status_code=404, detail="kind must be 'excel' or 'word'")
    sub = app.get_submission(c, submission_id)
    path = sub.outputs.get(kind)
    if not path or not Path(path).exists():
        raise HTTPException(status_code=404, detail="Output not ready yet")
    media, ext = MEDIA[kind]
    label = "Approved" if sub.status.value == "approved" else "Draft"
    name = f"{'Quote_Comparison' if kind == 'excel' else 'Quote_Summary'}_{sub.submission_id}_{label}.{ext}"
    return FileResponse(path, media_type=media, filename=name)
