"""Enrichment persistence: one row per provider attempt (FR-4).

The natural key (tenant_id, lead_id, provider) makes the writes idempotent
(Phase 7 entry blocker B1, 2026-12-24): LangGraph's fault-tolerance doc is
explicit that a retry re-runs the node from the start and does not make
external side effects happen exactly once — so the database, not the
application, decides that one provider is attempted once per lead, and a write
that races a retry updates the row instead of duplicating it.
"""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.db.models import Enrichment

# Mutable columns an upsert updates; the natural-key columns never change.
_MUTABLE = ("status", "confidence", "data", "error")


class EnrichmentsRepository:
    """Read and write enrichment attempts inside one tenant's boundary."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def upsert(self, **fields: object) -> None:
        """Insert the attempt row, or update it if this provider already has
        one for the lead (the natural key's conflict target)."""
        statement = pg_insert(Enrichment).values(**fields)
        statement = statement.on_conflict_do_update(
            index_elements=["tenant_id", "lead_id", "provider"],
            set_={column: statement.excluded[column] for column in _MUTABLE},
        )
        self._session.execute(statement)
        self._session.flush()

    def attempted_providers(self, tenant_id: UUID, lead_id: UUID) -> set[str]:
        """Providers with a completed attempt row for this lead — a retry must
        not call (and re-bill) them (B1). An ``error`` row means the attempt
        never completed, so that provider still owes the lead an attempt."""
        return set(
            self._session.scalars(
                select(Enrichment.provider).where(
                    Enrichment.tenant_id == tenant_id,
                    Enrichment.lead_id == lead_id,
                    Enrichment.status.in_(("succeeded", "no_usable_data")),
                )
            )
        )

    def has_usable_result(self, tenant_id: UUID, lead_id: UUID) -> bool:
        """Whether a stored attempt already produced a usable outcome (B1)."""
        return (
            self._session.scalar(
                select(Enrichment.id).where(
                    Enrichment.tenant_id == tenant_id,
                    Enrichment.lead_id == lead_id,
                    Enrichment.status == "succeeded",
                )
            )
            is not None
        )

    def for_lead(self, tenant_id: UUID, lead_id: UUID) -> list[Enrichment]:
        """The lead's enrichment attempts, oldest first."""
        return list(
            self._session.scalars(
                select(Enrichment)
                .where(
                    Enrichment.tenant_id == tenant_id,
                    Enrichment.lead_id == lead_id,
                )
                .order_by(Enrichment.created_at.asc())
            )
        )
