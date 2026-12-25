"""Application assembly: lifespan, middleware, exception handlers, routes."""

import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Final
from uuid import uuid4

import inngest.fast_api
import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import Response
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.base import RequestResponseEndpoint

from app import __version__
from app.api.v1.router import api_router
from app.config import Settings, get_settings
from app.errors import (
    AppException,
    handle_app_exception,
    handle_http_exception,
    handle_unexpected_error,
    handle_validation_error,
)
from app.logging_config import configure_logging
from app.workers.functions.enrichment import enrich_lead
from app.workers.functions.redrive import redrive_stale_received
from app.workers.functions.scoring import score_lead
from app.workers.inngest import inngest_client

API_PREFIX: Final = "/api/v1"
INNGEST_MOUNT: Final = "/api/inngest"
REQUEST_ID_HEADER: Final = "X-Request-ID"

logger: Final = structlog.get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Open shared resources on startup and close them on shutdown."""
    settings: Settings = app.state.settings
    logger.info(
        "application started", version=__version__, environment=settings.environment
    )
    yield
    logger.info("application stopped")


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build an application around explicit settings, never around the environment."""
    settings = settings or get_settings()
    configure_logging(settings)

    app = FastAPI(title="LeadRoute AI API", version=__version__, lifespan=lifespan)
    app.state.settings = settings
    app.include_router(api_router, prefix=API_PREFIX)
    # The Inngest dev server (and, later, the hosted service) calls this mount to
    # discover and run the registered functions.
    inngest.fast_api.serve(
        app, inngest_client, [enrich_lead, score_lead, redrive_stale_received]
    )
    _register_exception_handlers(app)
    app.middleware("http")(add_request_context)
    return app


def _register_exception_handlers(app: FastAPI) -> None:
    # The decorator form types each handler with its own exception class.
    app.exception_handler(AppException)(handle_app_exception)
    app.exception_handler(StarletteHTTPException)(handle_http_exception)
    app.exception_handler(RequestValidationError)(handle_validation_error)
    app.exception_handler(Exception)(handle_unexpected_error)


async def add_request_context(
    request: Request, call_next: RequestResponseEndpoint
) -> Response:
    """Give each request an id and log one line for it, with that id attached."""
    request_id = request.headers.get(REQUEST_ID_HEADER, uuid4().hex)
    structlog.contextvars.bind_contextvars(request_id=request_id)
    started = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        # Logged here, not in the 500 handler: only here is the request id
        # still bound to the log context.
        logger.exception(
            "request failed",
            request_id=request_id,
            method=request.method,
            path=request.url.path,
        )
        raise
    finally:
        structlog.contextvars.unbind_contextvars("request_id")
    response.headers[REQUEST_ID_HEADER] = request_id
    # Passed explicitly: the context is already unbound here, and the line must
    # carry the id.
    logger.info(
        "request handled",
        request_id=request_id,
        method=request.method,
        path=request.url.path,
        status_code=int(response.status_code),
        duration_ms=round((time.perf_counter() - started) * 1000, 1),
    )
    return response


app = create_app()
