"""The synchronous engine and session factory.

Synchronous SQLAlchemy by decision D-3 (2026-12-20): routes that touch the database are
declared ``def`` — not ``async def`` — so FastAPI runs them in its threadpool and the
event loop never stalls on a blocking call. The repository layer (Phase 5) is the seam
where an async engine could arrive; nothing above it may bypass these factories.
"""

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings


def create_database_engine(settings: Settings) -> Engine:
    """Build the application engine: the RLS-bound role from ``database_url``.

    ``pool_pre_ping`` revalidates connections taken from the pool, which absorbs the
    server-side disconnects a transaction-mode pooler can produce.
    """
    return create_engine(settings.database_url, pool_pre_ping=True)


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Bind sessions to the engine.

    ``expire_on_commit=False`` keeps attribute access after ``commit()`` from issuing a
    second query — a small thing for latency budgets, and harmless otherwise.
    """
    return sessionmaker(bind=engine, expire_on_commit=False)
