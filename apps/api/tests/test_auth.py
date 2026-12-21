"""Authentication and RBAC tests (Phase 4).

Decision P4-4: tokens are signed with a locally generated Ed25519 key and the JWKS
fetch is stubbed in-process — no test talks to a live Better Auth server. Every DB
assertion runs against the local/CI container through the fixtures in ``conftest``.
"""

import base64
import time
from collections.abc import Iterator
from uuid import UUID, uuid4

import jwt
import pytest
from app.auth import jwks
from app.db.models import Role, Tenant, User, UserRole
from app.security.tenant_isolation import set_current_tenant
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import sessionmaker

BETTER_AUTH_URL = "http://localhost:3000"
ADMIN_SUB = "better-auth-admin"
MEMBER_SUB = "better-auth-member"

KEY = Ed25519PrivateKey.generate()
PUBLIC_X = (
    base64.urlsafe_b64encode(KEY.public_key().public_bytes_raw()).rstrip(b"=").decode()
)
PUBLIC_JWK = {
    "kty": "OKP",
    "crv": "Ed25519",
    "x": PUBLIC_X,
    "kid": "test-key",
    "alg": "EdDSA",
}


class StubKey:
    """Mimics ``PyJWK``: the verifier reads ``.key``."""

    key = KEY.public_key()


@pytest.fixture
def stub_jwks(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Replace the JWKS fetch with the in-process public key."""
    monkeypatch.setattr(jwks, "get_signing_key", lambda settings, token: StubKey())


def make_token(sub: str, *, expires_in: int = 300, **claims: object) -> str:
    """Sign a token the way Better Auth's JWT plugin does (P4-3's iss/aud)."""
    now = int(time.time())
    payload = {
        "sub": sub,
        "iss": BETTER_AUTH_URL,
        "aud": BETTER_AUTH_URL,
        "iat": now,
        "exp": now + expires_in,
        **claims,
    }
    return jwt.encode(payload, KEY, algorithm="EdDSA")


@pytest.fixture
def auth_users(owner_engine) -> Iterator[dict[str, UUID]]:
    """One tenant with an active admin, an active member and an inactive user."""

    factory = sessionmaker(bind=owner_engine, expire_on_commit=False)
    tenant = Tenant(id=uuid4(), name="Auth Test Tenant", slug="auth-test-tenant")
    ids: dict[str, UUID] = {"tenant_id": tenant.id}
    with factory() as session:
        session.execute(text("SET statement_timeout = 0"))
        set_current_tenant(session, tenant.id)
        session.add(tenant)
        session.flush()
        for sub, email, active in (
            (ADMIN_SUB, "admin@example.com", True),
            (MEMBER_SUB, "member@example.com", True),
            ("better-auth-inactive", "gone@example.com", False),
        ):
            user = User(
                id=uuid4(),
                tenant_id=tenant.id,
                better_auth_id=sub,
                email=email,
                is_active=active,
            )
            session.add(user)
            session.flush()
            ids[sub] = user.id
        for sub, role_name in (
            (ADMIN_SUB, "admin"),
            (ADMIN_SUB, "member"),
            (MEMBER_SUB, "member"),
        ):
            # The role definitions are global and may not exist yet: this fixture
            # can run before any other fixture (or after the roundtrip emptied the
            # tables), so it creates whatever it needs.
            role = session.scalar(select(Role).where(Role.name == role_name))
            if role is None:
                role = Role(name=role_name)
                session.add(role)
                session.flush()
            session.add(
                UserRole(tenant_id=tenant.id, user_id=ids[sub], role_id=role.id)
            )
        session.commit()
    yield ids
    with factory() as session:
        session.execute(text("SET statement_timeout = 0"))
        set_current_tenant(session, tenant.id)
        session.delete(session.get(Tenant, tenant.id))
        session.commit()


def _headers(sub: str = ADMIN_SUB, **kwargs: object) -> dict[str, str]:
    return {"Authorization": f"Bearer {make_token(sub, **kwargs)}"}


def test_missing_token_is_unauthorized(client: TestClient) -> None:
    response = client.get("/api/v1/me")
    assert response.status_code == 401
    assert response.json()["code"] == "UNAUTHORIZED"


def test_garbage_token_is_unauthorized(client: TestClient) -> None:
    response = client.get("/api/v1/me", headers={"Authorization": "Bearer not-a-jwt"})
    assert response.status_code == 401
    assert response.json()["code"] == "UNAUTHORIZED"


def test_expired_token_is_unauthorized(
    client: TestClient, stub_jwks: None, auth_users: dict[str, UUID]
) -> None:
    response = client.get("/api/v1/me", headers=_headers(expires_in=-10))
    assert response.status_code == 401


def test_wrong_issuer_is_unauthorized(
    client: TestClient, stub_jwks: None, auth_users: dict[str, UUID]
) -> None:
    forged = jwt.encode(
        {
            "sub": ADMIN_SUB,
            "iss": "http://evil.example",
            "aud": BETTER_AUTH_URL,
            "iat": int(time.time()),
            "exp": int(time.time()) + 60,
        },
        KEY,
        algorithm="EdDSA",
    )
    response = client.get("/api/v1/me", headers={"Authorization": f"Bearer {forged}"})
    assert response.status_code == 401


def test_unknown_subject_is_unauthorized(
    client: TestClient, stub_jwks: None, auth_users: dict[str, UUID]
) -> None:
    response = client.get("/api/v1/me", headers=_headers("nobody-here"))
    assert response.status_code == 401


def test_inactive_user_is_unauthorized(
    client: TestClient, stub_jwks: None, auth_users: dict[str, UUID]
) -> None:
    response = client.get("/api/v1/me", headers=_headers("better-auth-inactive"))
    assert response.status_code == 401


def test_valid_token_returns_identity(
    client: TestClient, stub_jwks: None, auth_users: dict[str, UUID]
) -> None:
    response = client.get("/api/v1/me", headers=_headers(MEMBER_SUB))
    assert response.status_code == 200
    body = response.json()
    assert body["email"] == "member@example.com"
    assert body["better_auth_id"] == MEMBER_SUB
    assert body["tenant_id"] == str(auth_users["tenant_id"])


def test_member_is_forbidden_on_admin_route(
    client: TestClient, stub_jwks: None, auth_users: dict[str, UUID]
) -> None:
    response = client.get("/api/v1/me/admin-check", headers=_headers(MEMBER_SUB))
    assert response.status_code == 403
    assert response.json()["code"] == "FORBIDDEN"


def test_admin_passes_the_admin_route(
    client: TestClient, stub_jwks: None, auth_users: dict[str, UUID]
) -> None:
    response = client.get("/api/v1/me/admin-check", headers=_headers(ADMIN_SUB))
    assert response.status_code == 200
    assert response.json()["admin_access"] is True
