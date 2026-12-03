from __future__ import annotations

from fastapi import APIRouter

from quote_comparator import application as app
from quote_comparator.api.deps import ContainerDep, UserDep
from quote_comparator.api.schemas import ChatRequest, VerifyRequest
from quote_comparator.domain.models import AuditEvent, ChatAnswer

router = APIRouter(prefix="/submissions/{submission_id}", tags=["chat"])


@router.post("/chat", response_model=ChatAnswer)
def ask(c: ContainerDep, user: UserDep, submission_id: str, body: ChatRequest) -> ChatAnswer:
    answer = app.ask(c, submission_id, body.question)
    c.deps.audit.record(
        AuditEvent(
            submission_id=submission_id,
            actor=user.name,
            action="chat_question",
            detail={"question": body.question, "not_found": answer.not_found},
        )
    )
    return answer


@router.post("/verify")
def verify(c: ContainerDep, submission_id: str, body: VerifyRequest) -> dict[str, object]:
    return app.verify(c, submission_id, body.quote_id, body.item)
