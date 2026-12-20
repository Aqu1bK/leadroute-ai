"""Every failure leaves the API in one envelope: `code`, `message`, `details`."""

from collections.abc import Iterator

import pytest
from app.config import Settings
from app.errors import AppException, ErrorCode
from app.main import create_app
from fastapi import FastAPI
from fastapi.testclient import TestClient


def _app_with_failing_routes(settings: Settings) -> FastAPI:
    """The real application plus three routes that fail in controlled ways."""
    app = create_app(settings)

    @app.get("/boom")
    async def boom() -> None:
        raise RuntimeError("password=hunter2")

    @app.get("/missing")
    async def missing() -> None:
        raise AppException(404, ErrorCode.NOT_FOUND, "Lead not found")

    @app.get("/echo")
    async def echo(count: int) -> dict[str, int]:
        return {"count": count}

    return app


@pytest.fixture
def failing_client(settings: Settings) -> Iterator[TestClient]:
    """Server exceptions are answered, not raised, so the 500 handler is observable."""
    app = _app_with_failing_routes(settings)
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client


@pytest.mark.parametrize(
    ("method", "path", "status_code", "code"),
    [
        ("GET", "/api/v1/no-such-route", 404, "NOT_FOUND"),
        ("POST", "/api/v1/healthz", 405, "METHOD_NOT_ALLOWED"),
        ("GET", "/echo?count=abc", 422, "VALIDATION_ERROR"),
        ("GET", "/missing", 404, "NOT_FOUND"),
        ("GET", "/boom", 500, "INTERNAL_SERVER_ERROR"),
    ],
)
def test_failures_use_the_envelope(
    failing_client: TestClient,
    method: str,
    path: str,
    status_code: int,
    code: str,
) -> None:
    response = failing_client.request(method, path)

    assert response.status_code == status_code
    assert set(response.json()) == {"code", "message", "details"}
    assert response.json()["code"] == code
    assert response.headers["content-type"].startswith("application/json")


def test_unknown_route_is_not_found(failing_client: TestClient) -> None:
    response = failing_client.get("/api/v1/no-such-route")

    assert response.json() == {
        "code": "NOT_FOUND",
        "message": "Not Found",
        "details": [],
    }


def test_app_exception_keeps_its_message(failing_client: TestClient) -> None:
    response = failing_client.get("/missing")

    assert response.json() == {
        "code": "NOT_FOUND",
        "message": "Lead not found",
        "details": [],
    }


def test_validation_error_names_the_field(failing_client: TestClient) -> None:
    details = failing_client.get("/echo?count=abc").json()["details"]

    assert len(details) == 1
    # Pydantic locates the parameter as ("query", "count"); the location prefix stays.
    assert details[0]["field"] == "query.count"
    assert details[0]["message"]


def test_method_not_allowed_keeps_the_allow_header(failing_client: TestClient) -> None:
    response = failing_client.post("/api/v1/healthz")

    assert "GET" in response.headers["allow"]


def test_unhandled_error_does_not_leak_its_text(failing_client: TestClient) -> None:
    body = failing_client.get("/boom").json()

    assert body["message"] == "Internal server error"
    assert "hunter2" not in str(body)
