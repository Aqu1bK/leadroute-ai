"""Shared fixtures: an app built from fixed settings, never from the environment."""

from collections.abc import Iterator

import pytest
from app.config import Environment, Settings
from app.main import create_app
from fastapi.testclient import TestClient


@pytest.fixture
def settings() -> Settings:
    """Settings that ignore any `.env` file and any `ENVIRONMENT` variable."""
    return Settings(environment=Environment.LOCAL, _env_file=None)


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    """A client that runs the lifespan; server exceptions surface, not hide."""
    with TestClient(create_app(settings)) as test_client:
        yield test_client
