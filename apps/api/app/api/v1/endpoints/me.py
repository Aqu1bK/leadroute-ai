"""The authenticated caller's own surface: identity and an RBAC probe."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.auth.dependencies import CurrentUser, require_roles
from app.db.models import User

router = APIRouter(tags=["me"])


class MeResponse(BaseModel):
    """Who the caller is, per the verified token and the users table."""

    id: UUID
    email: str
    tenant_id: UUID
    better_auth_id: str | None


@router.get("/me", response_model=MeResponse)
def me(user: CurrentUser) -> MeResponse:
    """Return the caller's own identity; requires a valid token (P4-2, P4-3)."""
    user_row: User = user
    return MeResponse(
        id=user_row.id,
        email=user_row.email,
        tenant_id=user_row.tenant_id,
        better_auth_id=user_row.better_auth_id,
    )


class AdminCheckResponse(BaseModel):
    """Confirmation that the caller holds one of the administrative roles."""

    admin_access: bool
    email: str


@router.get("/me/admin-check", response_model=AdminCheckResponse)
def admin_check(
    user: Annotated[User, Depends(require_roles("admin", "owner"))],
) -> AdminCheckResponse:
    """Admit only tenants' admins and owners; members receive 403 (plan, Phase 4)."""
    return AdminCheckResponse(admin_access=True, email=user.email)
