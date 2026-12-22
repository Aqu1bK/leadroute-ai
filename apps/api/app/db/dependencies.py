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

    The connection is acquired eagerly, with a short retry ladder: a service
    container can refuse connections for a few seconds mid-suite (observed on CI,
    runs #10–#15, 2026-12-21 — "connection refused" on scattered requests while the
    identical suite passed locally, and again when re-run). Attempts: 0.5 s, 1 s,
    2 s backoff; a refusal that outlasts the ladder is real and surfaces as a 500.
    """
    unpooled = settings.environment is Environment.LOCAL
    session = _factory(settings.database_url, unpooled)()
    try:
        last_error: OperationalError | None = None
        for delay in (0.0, 0.5, 1.0, 2.0):
            if delay:
                time.sleep(delay)
            try:
                session.connection()
                last_error = None
                break
            except OperationalError as connect_error:
                last_error = connect_error
        if last_error is not None:
            raise last_error
        yield session
    finally:
        session.close()


DbSession = Annotated[Session, Depends(get_db)]
