"""Error envelope and exception handlers.

Every failure leaves the API in one JSON shape: `code`, `message`, `details`.
"""

import http
from enum import StrEnum
from typing import Any, Final

import structlog
from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

logger: Final = structlog.get_logger(__name__)


class ErrorCode(StrEnum):
    """Machine-readable codes a client can branch on."""

    VALIDATION_ERROR = "VALIDATION_ERROR"
    UNAUTHORIZED = "UNAUTHORIZED"
    FORBIDDEN = "FORBIDDEN"
    NOT_FOUND = "NOT_FOUND"
    METHOD_NOT_ALLOWED = "METHOD_NOT_ALLOWED"
    RATE_LIMITED = "RATE_LIMITED"
    INTERNAL_SERVER_ERROR = "INTERNAL_SERVER_ERROR"


_STATUS_CODES: Final[dict[int, str]] = {
    401: ErrorCode.UNAUTHORIZED,
    403: ErrorCode.FORBIDDEN,
    404: ErrorCode.NOT_FOUND,
    405: ErrorCode.METHOD_NOT_ALLOWED,
    422: ErrorCode.VALIDATION_ERROR,
    429: ErrorCode.RATE_LIMITED,
}


def _code_for(status_code: int) -> str:
    """The envelope code for a status raised by the framework."""
    if status_code in _STATUS_CODES:
        return _STATUS_CODES[status_code]
    if status_code >= http.HTTPStatus.INTERNAL_SERVER_ERROR:
        return ErrorCode.INTERNAL_SERVER_ERROR
    return http.HTTPStatus(status_code).phrase.replace(" ", "_").upper()


class ErrorDetail(BaseModel):
    """One specific problem, usually a field that failed validation."""

    field: str
    message: str


class ErrorEnvelope(BaseModel):
    """The body of every error response."""

    code: str
    message: str
    details: list[ErrorDetail] = []


class AppException(Exception):
    """An error the API reports to the caller with a public code and message."""

    def __init__(
        self,
        status_code: int,
        code: ErrorCode,
        message: str,
        details: list[ErrorDetail] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or []


def _error_response(
    status_code: int,
    code: str,
    message: str,
    details: list[ErrorDetail] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    envelope = ErrorEnvelope(code=code, message=message, details=details or [])
    return JSONResponse(
        status_code=status_code,
        content=envelope.model_dump(mode="json"),
        headers=headers,
    )


def _detail(error: Any) -> ErrorDetail:
    """Turn one Pydantic error into a field and a message."""
    field = ".".join(str(part) for part in error["loc"])
    return ErrorDetail(field=field, message=str(error["msg"]))


async def handle_app_exception(request: Request, exc: AppException) -> JSONResponse:
    """Report an error raised deliberately by application code."""
    return _error_response(exc.status_code, exc.code, exc.message, exc.details)


async def handle_http_exception(
    request: Request, exc: StarletteHTTPException
) -> JSONResponse:
    """Report framework-raised HTTP errors, such as unknown routes, in the envelope."""
    return _error_response(
        exc.status_code,
        _code_for(exc.status_code),
        str(exc.detail),
        headers=dict(exc.headers) if exc.headers else None,
    )


async def handle_validation_error(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    """Report malformed input field by field."""
    details = [_detail(error) for error in exc.errors()]
    return _error_response(
        http.HTTPStatus.UNPROCESSABLE_ENTITY,
        ErrorCode.VALIDATION_ERROR,
        "Request validation failed",
        details,
    )


async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    """Answer an unhandled exception without echoing its text.

    The request middleware has already logged the traceback, bound to the request id.
    """
    return _error_response(
        http.HTTPStatus.INTERNAL_SERVER_ERROR,
        ErrorCode.INTERNAL_SERVER_ERROR,
        "Internal server error",
    )
