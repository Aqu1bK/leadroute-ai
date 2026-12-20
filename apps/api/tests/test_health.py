"""The health endpoint reports liveness with exactly three keys."""

import pytest
from app import __version__
from app.config import Environment, Settings
from app.main import create_app
from fastapi.testclient import TestClient


def test_healthz_returns_ok_with_exactly_three_keys(client: TestClient) -> None:
    response = client.get("/api/v1/healthz")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "environment": "local",
        "version": __version__,
    }


def test_each_application_reports_its_own_settings() -> None:
    """Settings belong to the application instance, never to the process."""
    staging = Settings(environment=Environment.STAGING, _env_file=None)
    with TestClient(create_app(staging)) as client:
        response = client.get("/api/v1/healthz")

    assert response.json()["environment"] == "staging"


def test_every_response_carries_a_request_id(client: TestClient) -> None:
    response = client.get("/api/v1/healthz")

    assert response.headers["X-Request-ID"]


def test_caller_supplied_request_id_is_echoed(client: TestClient) -> None:
    response = client.get("/api/v1/healthz", headers={"X-Request-ID": "trace-42"})

    assert response.headers["X-Request-ID"] == "trace-42"


def test_access_log_line_carries_the_request_id(
    capsys: pytest.CaptureFixture[str], client: TestClient
) -> None:
    client.get("/api/v1/healthz", headers={"X-Request-ID": "trace-7"})

    lines = [
        line
        for line in capsys.readouterr().out.splitlines()
        if "request handled" in line
    ]

    assert len(lines) == 1
    assert "trace-7" in lines[0]
    assert "/api/v1/healthz" in lines[0]
