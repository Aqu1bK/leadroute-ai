"""FastAPI dependencies for database sessions.

One session factory per distinct URL, cached for the process: the engine belongs to
the application's lifetime, and a dependency can only see its own ``Settings``.
``prepare_threshold=None`` keeps every statement on the simple query protocol —
required behind transaction-mode poolers, harmless elsewhere.
"""

import time
from collections.abc import Generator
from functools import lru_cache
from typing import Annotated

from fastapi import Depends
from sqlalchemy.exc import OperationalError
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
    """One session per request, always closed.

    The local environment runs unpooled: a schema or role rebuild mid-development
    would otherwise strand pooled connections (see ``create_database_engine``).

    The connection is acquired eagerly, with one retry: a service container that
    restarts between health check and test refuses its first connection, and one
    transient refusal must not fail an otherwise valid request (observed on CI,
    run #14, 2026-12-21 — "connection refused", once, mid-suite).
    """
    unpooled = settings.environment is Environment.LOCAL
    session = _factory(settings.database_url, unpooled)()
    try:
        try:
            session.connection()
        except OperationalError:
            time.sleep(1.0)
            session.connection()
        yield session
    finally:
        session.close()


DbSession = Annotated[Session, Depends(get_db)]
