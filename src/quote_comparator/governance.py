"""Maker-checker workflow and approval policy.

Draft (AI) -> Reviewed (reviewer) -> Approved (a different approver, no open critical flags).
The recommendation never sees commission data: there is no commission field in the domain at all.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from quote_comparator.domain.models import Submission, SubmissionStatus

Role = Literal["reviewer", "approver", "admin"]


class User(BaseModel):
    name: str
    role: Role


class GovernanceError(PermissionError):
    pass


def can_review(user: User) -> bool:
    return user.role in ("reviewer", "approver", "admin")


def mark_reviewed(submission: Submission, user: User) -> Submission:
    if not can_review(user):
        raise GovernanceError(f"{user.name} ({user.role}) may not review submissions.")
    if submission.status != SubmissionStatus.DRAFT_READY:
        raise GovernanceError(f"Only a draft can be marked reviewed (status is '{submission.status.value}').")
    return submission.model_copy(update={"status": SubmissionStatus.REVIEWED, "reviewed_by": user.name})


def approve(submission: Submission, user: User) -> Submission:
    if user.role not in ("approver", "admin"):
        raise GovernanceError(f"{user.name} ({user.role}) may not approve submissions.")
    if submission.status != SubmissionStatus.REVIEWED:
        raise GovernanceError("A submission must be reviewed before it can be approved.")
    if submission.reviewed_by == user.name:
        raise GovernanceError("Maker-checker: the approver must be a different person from the reviewer.")
    if submission.open_critical_flags():
        codes = ", ".join(f.code for f in submission.open_critical_flags())
        raise GovernanceError(f"Resolve all critical flags before approval ({codes}).")
    return submission.model_copy(update={"status": SubmissionStatus.APPROVED, "approved_by": user.name})


def resolve_flag(submission: Submission, flag_id: str, resolution: str, user: User) -> Submission:
    if not resolution.strip():
        raise GovernanceError("A resolution reason is required.")
    if not can_review(user):
        raise GovernanceError(f"{user.name} ({user.role}) may not resolve flags.")
    sub = submission.model_copy(deep=True)
    for f in sub.flags:
        if f.flag_id == flag_id:
            f.resolution = resolution.strip()
            f.resolved_by = user.name
            return sub
    raise GovernanceError(f"Flag {flag_id} not found.")
