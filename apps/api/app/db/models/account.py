"""The account tables: tenants, roles, users and the user-role join.

Tenant-scoped tables carry ``tenant_id`` and get an RLS policy in the initial migration
(docs/adr/ADR-004). ``roles`` is global by design: the role definitions are the same for
every tenant, so it has no ``tenant_id`` and no policy; the application role gets
read-only access to it.
"""

from enum import StrEnum
from uuid import UUID

from sqlalchemy import Boolean, ForeignKey, String, Text, UniqueConstraint, Uuid, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.models.base import Base, TimestampMixin


class RoleName(StrEnum):
    """The role definitions Phase 4's RBAC builds on (build plan, Phase 4)."""

    OWNER = "owner"
    ADMIN = "admin"
    MEMBER = "member"


class Tenant(TimestampMixin, Base):
    """A customer account. The root of every other tenant-scoped row."""

    __tablename__ = "tenants"

    id: Mapped[UUID] = mapped_column(
        Uuid, primary_key=True, server_default=text("gen_random_uuid()")
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    slug: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    # Per-tenant webhook HMAC key (migration 0003). NULL means unsigned webhooks are
    # accepted in the local environment only; never logged, never returned (PM-1).
    webhook_hmac_secret: Mapped[str | None] = mapped_column(Text, nullable=True)
    # The tenant's buying persona, injected into the scoring system prompt
    # (decision P7-4, migration 0006). NULL falls back to the product's default
    # persona; capped in length by the scoring prompt builder, not the column.
    persona: Mapped[str | None] = mapped_column(Text, nullable=True)


class Role(TimestampMixin, Base):
    """A global role definition. Not tenant-scoped; readable by the application role."""

    __tablename__ = "roles"

    id: Mapped[UUID] = mapped_column(
        Uuid, primary_key=True, server_default=text("gen_random_uuid()")
    )
    name: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)


class User(TimestampMixin, Base):
    """A person inside one tenant.

    ``better_auth_id`` stays nullable until Phase 4 links Better Auth's account to this
    row; the unique constraint is already in place for that moment.
    """

    __tablename__ = "users"
    __table_args__ = (UniqueConstraint("tenant_id", "email"),)

    id: Mapped[UUID] = mapped_column(
        Uuid, primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    better_auth_id: Mapped[str | None] = mapped_column(
        String(255), nullable=True, unique=True
    )
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    display_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class UserRole(TimestampMixin, Base):
    """One user holding one role inside one tenant."""

    __tablename__ = "user_roles"

    id: Mapped[UUID] = mapped_column(
        Uuid, primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("roles.id"), nullable=False)
