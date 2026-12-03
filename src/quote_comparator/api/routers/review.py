from __future__ import annotations

from fastapi import APIRouter

from quote_comparator import application as app
from quote_comparator.api.deps import ContainerDep, UserDep
from quote_comparator.api.routers.submissions import summarize
from quote_comparator.api.schemas import ResolveFlagRequest, ReviewRequest, SubmissionSummary

router = APIRouter(prefix="/submissions/{submission_id}", tags=["review & approval"])


@router.post("/review", response_model=SubmissionSummary)
def submit_review(c: ContainerDep, user: UserDep, submission_id: str, body: ReviewRequest) -> SubmissionSummary:
    """Confirm/reject suggested clause matches and resolve flags; resumes the paused pipeline."""
    sub = app.submit_review(c, submission_id, groups=body.groups, flags=body.flags, actor=user.name, role=user.role)
    return summarize(sub)


@router.post("/flags/{flag_id}/resolve", response_model=SubmissionSummary)
def resolve_flag(
    c: ContainerDep, user: UserDep, submission_id: str, flag_id: str, body: ResolveFlagRequest
) -> SubmissionSummary:
    return summarize(app.resolve_flag(c, submission_id, flag_id, body.resolution, user))


@router.post("/mark-reviewed", response_model=SubmissionSummary)
def mark_reviewed(c: ContainerDep, user: UserDep, submission_id: str) -> SubmissionSummary:
    return summarize(app.mark_reviewed(c, submission_id, user))


@router.post("/approve", response_model=SubmissionSummary)
def approve(c: ContainerDep, user: UserDep, submission_id: str) -> SubmissionSummary:
    return summarize(app.approve(c, submission_id, user))
