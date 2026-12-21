"""Lead reading tests (Phase 5, FR-2).

The fixtures reuse the Ed25519 token stub from the auth tests: leads belong to one
tenant, the caller is its admin, and another tenant's lead id must behave as a 404.
"""

from collections.abc import Iterator
from uuid import UUID, uuid4

import pytest
from app.db.models import Lead, Role, Tenant, User, UserRole
from app.security.tenant_isolation import set_current_tenant
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import sessionmaker

from tests.test_auth import ADMIN_SUB, KEY, make_token, stub_jwks  # noqa: F401

OTHER_TENANT_LEAD_ID: UUID | None = None

pytestmark = pytest.mark.usefixtures("stub_jwks")


@pytest.fixture
def lead_fixture(owner_engine) -> Iterator[dict[str, UUID | list[UUID]]]:
    """One tenant: an admin user and three leads in two statuses."""

    tenant = Tenant(id=uuid4(), name="Lead Test Tenant", slug="lead-test-tenant")
    ids: dict[str, UUID] = {"tenant_id": tenant.id}
    lead_ids: list[UUID] = []
    with sessionmaker(bind=owner_engine, expire_on_commit=False)() as s:
        s.execute(text("SET statement_timeout = 0"))
        set_current_tenant(s, tenant.id)
        s.add(tenant)
        s.flush()
        admin = User(
            id=uuid4(),
            tenant_id=tenant.id,
            better_auth_id=ADMIN_SUB,
            email="admin@leadtest.example",
            is_active=True,
        )
        s.add(admin)
        s.flush()
        ids["admin_user_id"] = admin.id
        role = s.scalar(select(Role).where(Role.name == "member"))
        if role is None:
            role = Role(name="member")
            s.add(role)
            s.flush()
        s.add(UserRole(tenant_id=tenant.id, user_id=admin.id, role_id=role.id))
        statuses = ["received", "received", "qualified"]
        for n, status in enumerate(statuses, start=1):
            lead = Lead(
                id=uuid4(),
                tenant_id=tenant.id,
                source="lead-fixture",
                status=status,
                payload={"n": n},
                dedup_key=f"lead-fixture-{n}",
            )
            s.add(lead)
            s.flush()
            lead_ids.append(lead.id)
        s.commit()
    yield {"tenant_id": tenant.id, "lead_ids": lead_ids, "admin_user_id": admin.id}
    with sessionmaker(bind=owner_engine, expire_on_commit=False)() as s:
        s.execute(text("SET statement_timeout = 0"))
        set_current_tenant(s, tenant.id)
        s.delete(s.get(Tenant, tenant.id))
        s.commit()


@pytest.fixture
def other_tenant_lead(owner_engine) -> Iterator[UUID]:
    """One lead in a different tenant — the id the caller must not be able to read."""

    tenant = Tenant(id=uuid4(), name="Other Tenant", slug="other-lead-tenant")
    with sessionmaker(bind=owner_engine, expire_on_commit=False)() as s:
        s.execute(text("SET statement_timeout = 0"))
        set_current_tenant(s, tenant.id)
        s.add(tenant)
        lead = Lead(
            id=uuid4(), tenant_id=tenant.id, source="other", payload={"secret": True}
        )
        s.add(lead)
        s.flush()
        lead_id = lead.id
        s.commit()
    yield lead_id
    with sessionmaker(bind=owner_engine, expire_on_commit=False)() as s:
        s.execute(text("SET statement_timeout = 0"))
        set_current_tenant(s, tenant.id)
        s.delete(s.get(Tenant, tenant.id))
        s.commit()


def test_list_returns_the_tenant_leads(client: TestClient, lead_fixture: dict) -> None:
    response = client.get(
        "/api/v1/leads",
        headers={"Authorization": f"Bearer {make_token(ADMIN_SUB)}"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 3
    assert len(body["items"]) == 3
    assert {item["dedup_key"] for item in body["items"]} == {
        "lead-fixture-1",
        "lead-fixture-2",
        "lead-fixture-3",
    }


def test_list_filters_by_status(client: TestClient, lead_fixture: dict) -> None:
    response = client.get(
        "/api/v1/leads",
        params={"status": "qualified"},
        headers={"Authorization": f"Bearer {make_token(ADMIN_SUB)}"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    assert body["items"][0]["status"] == "qualified"


def test_list_paginates(client: TestClient, lead_fixture: dict) -> None:
    response = client.get(
        "/api/v1/leads",
        params={"limit": 2, "offset": 1},
        headers={"Authorization": f"Bearer {make_token(ADMIN_SUB)}"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 3
    assert len(body["items"]) == 2
    assert body["limit"] == 2
    assert body["offset"] == 1


def test_lead_detail_returns_the_payload(
    client: TestClient, lead_fixture: dict
) -> None:
    lead_id = UUID(str(lead_fixture["lead_ids"][0]))
    response = client.get(
        f"/api/v1/leads/{lead_id}",
        headers={"Authorization": f"Bearer {make_token(ADMIN_SUB)}"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["id"] == str(lead_id)
    assert body["payload"] == {"n": 1}
    assert body["status"] == "received"


def test_another_tenants_lead_is_not_found(
    client: TestClient, lead_fixture: dict, other_tenant_lead: UUID
) -> None:
    response = client.get(
        f"/api/v1/leads/{other_tenant_lead}",
        headers={"Authorization": f"Bearer {make_token(ADMIN_SUB)}"},
    )
    assert response.status_code == 404
    assert response.json()["code"] == "NOT_FOUND"


def test_leads_require_a_token(client: TestClient, lead_fixture: dict) -> None:
    response = client.get("/api/v1/leads")
    assert response.status_code == 401
