"""Tenant persistence for the paths that have no authenticated user (webhooks)."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Tenant


class TenantsRepository:
    """Read tenants by their public identifiers."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def get_by_slug(self, slug: str) -> Tenant | None:
        """One tenant by slug. The webhook secret is never selected into logs."""
        return self._session.scalar(select(Tenant).where(Tenant.slug == slug))
