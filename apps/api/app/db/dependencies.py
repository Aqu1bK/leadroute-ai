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

from app.config import Settings, get_app_settings


@lru_cache
def _factory(database_url: str) -> sessionmaker[Session]:
    from app.db.engine import create_database_engine  # noqa: PLC0415 (avoids a cycle)

    engine = create_database_engine(
        database_url, connect_args={"prepare_threshold": None}
    )
    return sessionmaker(bind=engine, expire_on_commit=False)


def get_db(
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> Generator[Session, None, None]:
    """One session per request, always closed."""
    session = _factory(settings.database_url)()
    try:
        yield session
    finally:
        session.close()


DbSession = Annotated[Session, Depends(get_db)]
