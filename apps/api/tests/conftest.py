"""Shared fixtures: an app built from fixed settings, never from the environment."""

import os
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from app.config import Environment, Settings
from app.db.models import Lead, Role, RoleName, Tenant
from app.main import create_app
from app.security.tenant_isolation import set_current_tenant
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

APPS_API_DIR = Path(__file__).resolve().parents[1]

# The defaults are the throwaway credentials of the local Docker container and CI's
# service container (docker run … -e POSTGRES_PASSWORD=postgres). Override them with
# OWNER_DATABASE_URL / DATABASE_URL for any other database.
LOCAL_OWNER_URL = "postgresql+psycopg://postgres:postgres@localhost:5432/postgres"
LOCAL_APP_URL = "postgresql+psycopg://leadroute_app:leadroute@localhost:5432/postgres"


def _owner_url() -> str:
    return os.environ.get("OWNER_DATABASE_URL", LOCAL_OWNER_URL)


def _app_url() -> str:
    return os.environ.get("DATABASE_URL", LOCAL_APP_URL)


def make_alembic_config() -> AlembicConfig:
    """Alembic configuration anchored at apps/api, independent of the process cwd."""
    config = AlembicConfig(str(APPS_API_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(APPS_API_DIR / "alembic"))
    return config


@pytest.fixture
def settings() -> Settings:
    """Settings that ignore any `.env` file and any `ENVIRONMENT` variable."""
    return Settings(environment=Environment.LOCAL, _env_file=None)


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    """A client that runs the lifespan; server exceptions surface, not hide."""
    with TestClient(create_app(settings)) as test_client:
        yield test_client


# ---- Phase 3: database fixtures ------------------------------------------------------

# The owner's hard requirement (decision D-4, 2026-12-20): every isolation test connects
# as `leadroute_app` — the app_engine/app_session fixtures — never as the administrative
# role. RLS exempts table owners, so owner-run tests would pass against broken policies
# and prove nothing.


@pytest.fixture(scope="session")
def database() -> Iterator[None]:
    """The migrated schema, or skip when Postgres is unreachable.

    Migrations run through the administrative URL. Both URLs are pinned into the process
    environment first, so alembic cannot pick up a different DSN from a `.env` file. One
    test below downgrades and re-upgrades the schema: run these tests against a
    throwaway database only.
    """
    owner_url, app_url = _owner_url(), _app_url()
    os.environ["OWNER_DATABASE_URL"] = owner_url
    os.environ["DATABASE_URL"] = app_url
    probe = create_engine(owner_url)
    try:
        with probe.connect() as connection:
            connection.execute(text("SELECT 1"))
    except OperationalError as error:
        pytest.skip(
            f"Postgres unreachable at {owner_url!r}: start the container "
            f"or set OWNER_DATABASE_URL ({error})"
        )
    finally:
        probe.dispose()
    alembic_command.upgrade(make_alembic_config(), "head")
    yield


@pytest.fixture(scope="session")
def owner_engine(database: None) -> Iterator[Engine]:
    """The administrative-role engine; migrations and fixture data use it."""
    engine = create_engine(_owner_url())
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def app_engine(database: None) -> Iterator[Engine]:
    """The application-role engine (leadroute_app): what every test must go through."""
    engine = create_engine(_app_url())
    yield engine
    engine.dispose()


@pytest.fixture
def app_session(app_engine: Engine) -> Iterator[Session]:
    """A session as the application role, rolled back when the test ends."""
    session = sessionmaker(bind=app_engine, expire_on_commit=False)()
    yield session
    session.rollback()
    session.close()


@dataclass
class IsolatedTenants:
    """Two tenants with one lead each, plus the global role ids."""

    tenant_a_id: UUID
    tenant_b_id: UUID
    lead_a_id: UUID
    lead_b_id: UUID
    role_ids: dict[str, UUID]


@pytest.fixture
def isolated_tenants(owner_engine: Engine) -> Iterator[IsolatedTenants]:
    """Two tenants with one lead each, written through the administrative connection.

    On a superuser connection RLS is bypassed outright; the tenant setting is supplied
    anyway so the fixture behaves identically on hosts where the administrative role is
    subject to RLS (FORCE, per docs/adr/ADR-004). Each ``set_current_tenant`` call
    overwrites the transaction's setting, so one transaction can write both tenants.
    Cleanup deletes the tenants — the CASCADE foreign keys remove the rest — with the
    same per-tenant setting.
    """
    factory = sessionmaker(bind=owner_engine, expire_on_commit=False)
    role_ids: dict[str, UUID] = {}
    tenant_a = Tenant(id=uuid4(), name="Test Tenant A", slug="test-tenant-a")
    tenant_b = Tenant(id=uuid4(), name="Test Tenant B", slug="test-tenant-b")
    with factory() as session:
        for role_name in RoleName:
            role = session.scalar(select(Role).where(Role.name == role_name.value))
            if role is None:
                role = Role(name=role_name.value)
                session.add(role)
                session.flush()
            role_ids[role_name.value] = role.id
        set_current_tenant(session, tenant_a.id)
        session.add(tenant_a)
        lead_a = Lead(
            id=uuid4(),
            tenant_id=tenant_a.id,
            source="fixture",
            payload={"side": "a"},
            dedup_key="fixture-lead-a",
        )
        session.add(lead_a)
        set_current_tenant(session, tenant_b.id)
        session.add(tenant_b)
        lead_b = Lead(
            id=uuid4(),
            tenant_id=tenant_b.id,
            source="fixture",
            payload={"side": "b"},
            dedup_key="fixture-lead-b",
        )
        session.add(lead_b)
        session.commit()
    data = IsolatedTenants(
        tenant_a_id=tenant_a.id,
        tenant_b_id=tenant_b.id,
        lead_a_id=lead_a.id,
        lead_b_id=lead_b.id,
        role_ids=role_ids,
    )
    yield data
    with factory() as session:
        for tenant in (tenant_a, tenant_b):
            set_current_tenant(session, tenant.id)
            session.delete(session.get(Tenant, tenant.id))
        session.commit()
