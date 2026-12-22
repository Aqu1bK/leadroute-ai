"""Enrichment persistence: one row per provider attempt (FR-4)."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Enrichment


class EnrichmentsRepository:
    """Read and write enrichment attempts inside one tenant's boundary."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create(self, **fields: object) -> Enrichment:
        enrichment = Enrichment(**fields)
        self._session.add(enrichment)
        self._session.flush()
        return enrichment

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
