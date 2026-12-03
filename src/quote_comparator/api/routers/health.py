from __future__ import annotations

from fastapi import APIRouter

from quote_comparator import application as app
from quote_comparator.api.deps import ContainerDep
from quote_comparator.domain.models import AuditEvent
from quote_comparator.services.portfolio import Portfolio

router = APIRouter(tags=["operations"])


@router.get("/health")
def health(c: ContainerDep) -> dict[str, object]:
    return {"status": "ok", "llm_provider": c.deps.llm.name, "pipeline_enabled": c.settings.pipeline_enabled}


@router.get("/ops/summary")
def ops_summary(c: ContainerDep) -> dict[str, object]:
    return app.ops_summary(c)


@router.get("/audit", response_model=list[AuditEvent])
def audit(c: ContainerDep, submission_id: str | None = None) -> list[AuditEvent]:
    return c.deps.audit.events(submission_id)


@router.get("/clients/{client_name}/portfolio", response_model=Portfolio)
def portfolio(c: ContainerDep, client_name: str) -> Portfolio:
    return app.client_portfolio(c, client_name)
