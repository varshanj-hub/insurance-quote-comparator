"""FastAPI application factory.  Run: uvicorn quote_comparator.api.main:app"""

from __future__ import annotations

import mimetypes
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from quote_comparator import application, observability
from quote_comparator.api.routers import chat, health, review, submissions
from quote_comparator.application import NotFoundError, PipelineDisabledError
from quote_comparator.bootstrap import get_container
from quote_comparator.governance import GovernanceError
from quote_comparator.services.ingestion import IngestionError
from quote_comparator.settings import Settings

log = observability.get_logger(__name__)

# The single-page web app (plain HTML/CSS/JS, packaged with the code; no build step, no CDN).
WEB_DIR = Path(__file__).resolve().parents[1] / "web"
# Windows can map .js/.css to other types in the registry, which browsers then refuse to run or apply.
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")
# The page loads nothing from other origins and runs no inline script. /docs keeps FastAPI's own (CDN) page.
PAGE_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; "
        "font-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-cache",
}


def create_app() -> FastAPI:
    observability.configure_logging(Settings().log_level, json_logs=True)  # no get_settings(): it creates DATA_DIR

    @asynccontextmanager
    async def lifespan(api: FastAPI) -> AsyncIterator[None]:
        # Processing runs in this process, so anything still 'processing' from before this start was abandoned
        # by a previous run (crash, restart, redeploy): mark it failed so a broker can retry it.
        started_at = datetime.now(UTC)
        try:
            container = api.dependency_overrides.get(get_container, get_container)()
            marked = application.recover_interrupted(container, started_at)
            if marked:
                log.warning("interrupted_submissions_marked_failed", submission_ids=marked)
        except Exception as exc:  # never block startup (e.g. database briefly unavailable); /health still answers
            log.error("startup_recovery_failed", error=str(exc))
        yield

    api = FastAPI(
        lifespan=lifespan,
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

    @api.get("/", include_in_schema=False)
    async def page() -> FileResponse:
        """The web app: upload, progress, results and questions on one page. It calls the API below."""
        return FileResponse(WEB_DIR / "index.html", media_type="text/html; charset=utf-8", headers=PAGE_HEADERS)

    for r in (health.router, submissions.router, review.router, chat.router):
        api.include_router(r)
    api.mount("/static", StaticFiles(directory=WEB_DIR / "static"), name="static")
    return api


app = create_app()
