"""The synchronous engine and session factory.

Synchronous SQLAlchemy by decision D-3 (2026-12-20): routes that touch the database are
declared ``def`` — not ``async def`` — so FastAPI runs them in its threadpool and the
event loop never stalls on a blocking call. The repository layer (Phase 5) is the seam
where an async engine could arrive; nothing above it may bypass these factories.
"""

from collections.abc import Mapping

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker


def create_database_engine(
    database_url: str, connect_args: Mapping[str, object] | None = None
) -> Engine:
    """Build the application engine for one URL.

    ``pool_pre_ping`` revalidates connections taken from the pool, which absorbs the
    server-side disconnects a transaction-mode pooler can produce. Callers pass
    driver-specific ``connect_args`` — for psycopg, ``prepare_threshold=None`` keeps
    statements on the simple query protocol behind transaction-mode poolers.
    """
    return create_engine(
        database_url, pool_pre_ping=True, connect_args=dict(connect_args or {})
    )


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Bind sessions to the engine.

    ``expire_on_commit=False`` keeps attribute access after ``commit()`` from issuing a
    second query — a small thing for latency budgets, and harmless otherwise.
    """
    return sessionmaker(bind=engine, expire_on_commit=False)
