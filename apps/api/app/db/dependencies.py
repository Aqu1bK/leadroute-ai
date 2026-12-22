"""FastAPI dependencies for database sessions.

One session factory per distinct URL, cached for the process: the engine belongs to
the application's lifetime, and a dependency can only see its own ``Settings``.
``prepare_threshold=None`` keeps every statement on the simple query protocol —
required behind transaction-mode poolers, harmless elsewhere.
"""

from collections.abc import Generator
from functools import lru_cache
from typing import Annotated

from fastapi import Depends
from sqlalchemy.orm import Session, sessionmaker

from app.config import Environment, Settings, get_app_settings


@lru_cache
def _factory(database_url: str, unpooled: bool) -> sessionmaker[Session]:
    from app.db.engine import create_database_engine  # noqa: PLC0415 (avoids a cycle)

    engine = create_database_engine(
        database_url,
        connect_args={"prepare_threshold": None},
        unpooled=unpooled,
    )
    return sessionmaker(bind=engine, expire_on_commit=False)


def get_db(
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> Generator[Session, None, None]:
    """One session per request, always closed — and always LAZY.

    The session connects on its first query, never on acquisition: a request that
    fails token verification (or is otherwise answered early) must not open a
    database connection — on a fresh database the application role does not even
    exist until the schema fixture has run alembic (CI runs #10-#16 failed exactly
    there, 2026-12-21).

    The local environment runs unpooled: a schema or role rebuild mid-development
    would otherwise strand pooled connections (see ``create_database_engine``).
    """
    unpooled = settings.environment is Environment.LOCAL
    session = _factory(settings.database_url, unpooled)()
    try:
        yield session
    finally:
        session.close()


DbSession = Annotated[Session, Depends(get_db)]


def open_session(settings: Settings) -> Session:
    """Open an application-role session outside the request cycle.

    Same laziness and pooling rules as ``get_db``; the caller closes it.
    """
    return open_owner_session(settings, url=settings.database_url)


def open_owner_session(settings: Settings, *, url: str | None = None) -> Session:
    """Open an administrative-role session (sweeps, scripts).

    Administrative sweeps must see across tenants, so they run through the
    administrative connection; per-tenant visibility still comes from binding the
    tenant setting (docs/adr/ADR-004).
    """
    unpooled = settings.environment is Environment.LOCAL
    return _factory(url or settings.owner_database_url, unpooled)()
