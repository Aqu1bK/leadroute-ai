"""Lead persistence: every query carries the caller's ``tenant_id`` (ADR-004)."""

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import Lead


class LeadsRepository:
    """Read and write leads inside one tenant's boundary."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def get(self, tenant_id: UUID, lead_id: UUID) -> Lead | None:
        """One lead by id inside the tenant; any other tenant's id is a miss."""
        return self._session.scalar(
            select(Lead).where(Lead.tenant_id == tenant_id, Lead.id == lead_id)
        )

    def get_by_dedup_key(self, tenant_id: UUID, dedup_key: str) -> Lead | None:
        """The lead that already carries this dedup key, if any."""
        return self._session.scalar(
            select(Lead).where(
                Lead.tenant_id == tenant_id,
                Lead.dedup_key == dedup_key,
            )
        )

    def create(self, **fields: object) -> Lead:
        """Insert one lead. The caller commits."""
        lead = Lead(**fields)
        self._session.add(lead)
        self._session.flush()
        return lead

    def list(
        self,
        tenant_id: UUID,
        *,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Sequence[Lead]:
        """A page of the tenant's leads, newest first."""
        statement = select(Lead).where(Lead.tenant_id == tenant_id)
        if status is not None:
            statement = statement.where(Lead.status == status)
        statement = statement.order_by(Lead.created_at.desc(), Lead.id.desc())
        statement = statement.limit(limit).offset(offset)
        return self._session.scalars(statement).all()

    def count(self, tenant_id: UUID, *, status: str | None = None) -> int:
        """How many leads the tenant has, optionally by status."""
        statement = (
            select(func.count()).select_from(Lead).where(Lead.tenant_id == tenant_id)
        )
        if status is not None:
            statement = statement.where(Lead.status == status)
        count: int | None = self._session.scalar(statement)
        return count or 0
