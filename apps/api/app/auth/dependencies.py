"""Authentication and RBAC dependencies (Phase 4).

The flow: bearer token → verified against Better Auth's JWKS (decision P4-3) → the
subject is matched to a `users` row by `better_auth_id` (decision P4-2 — the tenant
never comes from a JWT claim) → the tenant is bound on the session for row-level
security → `require_roles` checks the caller's roles inside that tenant.
"""

from collections.abc import Callable
from typing import Annotated

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt import InvalidTokenError
from sqlalchemy import select

from app.auth.verifier import verify_token
from app.config import Settings, get_app_settings
from app.db.dependencies import DbSession
from app.db.models import Role, User, UserRole
from app.errors import AppException, ErrorCode
from app.security.tenant_isolation import set_current_better_auth_id, set_current_tenant

_bearer = HTTPBearer(auto_error=False)


def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    db: DbSession,
) -> User:
    """Verify the bearer token and return the matching, active user row."""
    if credentials is None:
        raise AppException(401, ErrorCode.UNAUTHORIZED, "Missing bearer token")
    try:
        claims = verify_token(settings, credentials.credentials)
    except InvalidTokenError as error:
        raise AppException(
            401, ErrorCode.UNAUTHORIZED, "Invalid or expired token"
        ) from error
    subject = claims.get("sub")
    if not subject:
        raise AppException(401, ErrorCode.UNAUTHORIZED, "Token has no subject")
    # Identity before tenant: the self-lookup disjunct in the users policy (migration
    # 0002) admits the caller's own row while the session is otherwise unbound.
    set_current_better_auth_id(db, str(subject))
    user = db.scalar(
        select(User).where(
            User.better_auth_id == subject,
            User.is_active.is_(True),
        )
    )
    if user is None:
        raise AppException(401, ErrorCode.UNAUTHORIZED, "Unknown user")
    # Tenant injection: bind the row-level-security setting for the rest of the
    # request's queries (docs/adr/ADR-004).
    set_current_tenant(db, user.tenant_id)
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_roles(*allowed: str) -> Callable[..., User]:
    """Build a dependency that admits callers holding one of ``allowed`` roles.

    Role names are the global definitions seeded in Phase 3 (owner, admin, member);
    membership is checked inside the caller's own tenant only.
    """
    allowed_names = frozenset(allowed)

    def dependency(user: CurrentUser, db: DbSession) -> User:
        held = set(
            db.scalars(
                select(Role.name)
                .join(UserRole, UserRole.role_id == Role.id)
                .where(
                    UserRole.user_id == user.id,
                    UserRole.tenant_id == user.tenant_id,
                )
            )
        )
        if not held.intersection(allowed_names):
            raise AppException(
                403,
                ErrorCode.FORBIDDEN,
                "Requires one of: " + ", ".join(sorted(allowed_names)),
            )
        return user

    return dependency
