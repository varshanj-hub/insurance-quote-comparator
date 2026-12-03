"""FastAPI application factory.  Run: uvicorn quote_comparator.api.main:app"""

from __future__ import annotations

import time
import uuid
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from quote_comparator import observability
from quote_comparator.api.routers import chat, health, review, submissions
from quote_comparator.application import NotFoundError, PipelineDisabledError
from quote_comparator.governance import GovernanceError
from quote_comparator.services.ingestion import IngestionError

log = observability.get_logger(__name__)


def create_app() -> FastAPI:
    observability.configure_logging(json_logs=True)
    api = FastAPI(
        title="Insurance Quote Comparator",
        version="0.1.0",
        description="AI-assisted comparison of Property All Risks quotations for broker review.",
    )

    @api.middleware("http")
    async def request_context(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        request_id = request.headers.get("x-request-id", uuid.uuid4().hex[:12])
        start = time.perf_counter()
        response = await call_next(request)
        response.headers["x-request-id"] = request_id
        log.info(
            "request",
            method=request.method,
            path=request.url.path,
            status=response.status_code,
            ms=round((time.perf_counter() - start) * 1000, 1),
            request_id=request_id,
        )
        return response

    def handler(status: int) -> Callable[[Request, Exception], Awaitable[JSONResponse]]:
        async def _handle(_: Request, exc: Exception) -> JSONResponse:
            detail = exc.args[0] if exc.args else str(exc)
            return JSONResponse(status_code=status, content={"detail": str(detail)})

        return _handle

    api.add_exception_handler(NotFoundError, handler(404))
    api.add_exception_handler(GovernanceError, handler(403))
    api.add_exception_handler(IngestionError, handler(400))
    api.add_exception_handler(ValueError, handler(400))
    api.add_exception_handler(PipelineDisabledError, handler(503))

    for r in (health.router, submissions.router, review.router, chat.router):
        api.include_router(r)
    return api


app = create_app()
