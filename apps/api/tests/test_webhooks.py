"""Webhook intake tests (Phase 5, FR-1).

Signature tests sign the exact bytes the client sends. The Inngest send is stubbed
with a recorder (decision PM-4); the latency assertion uses a generous margin — the
done-when's 50 ms bar is measured by hand against a real server, not in CI.
"""

import hashlib
import hmac
import json
import time
import warnings
from collections.abc import Iterator
from uuid import UUID, uuid4

import pytest
from app.db.models import Lead, Tenant
from app.security.tenant_isolation import set_current_tenant
from app.workers import inngest as inngest_module
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import sessionmaker

SECRET = "test-webhook-secret"
SLUG = "webhook-test-tenant"


@pytest.fixture(autouse=True)
def sent_events(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """Stub the Inngest send (P4-4's no-network rule, Phase 5 edition).

    The send now runs on a daemon thread with its own event loop, so the recorder
    is synchronous (the thread wraps it in ``asyncio.run``) and every test polls
    for its event instead of trusting task scheduling.
    """
    events: list[str] = []

    def recorder(event: object) -> list[str]:
        events.append(getattr(event, "name", ""))
        return ["evt-id"]

    monkeypatch.setattr(inngest_module.inngest_client, "send", recorder)
    yield events


def _wait_for_event(events: list[str], timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and not events:
        time.sleep(0.05)
    return bool(events)


@pytest.fixture
def webhook_tenant(owner_engine) -> Iterator[dict[str, UUID | str]]:
    """One tenant with a webhook secret, cleaned up afterwards."""

    tenant = Tenant(
        id=uuid4(), name="Webhook Tenant", slug=SLUG, webhook_hmac_secret=SECRET
    )
    with sessionmaker(bind=owner_engine, expire_on_commit=False)() as s:
        s.execute(text("SET statement_timeout = 0"))
        set_current_tenant(s, tenant.id)
        s.add(tenant)
        s.commit()
    yield {"tenant_id": tenant.id}
    with sessionmaker(bind=owner_engine, expire_on_commit=False)() as s:
        s.execute(text("SET statement_timeout = 0"))
        set_current_tenant(s, tenant.id)
        s.delete(s.get(Tenant, tenant.id))
        s.commit()


def _signed(body: dict, secret: str = SECRET) -> dict[str, str]:
    raw = json.dumps(body).encode()
    digest = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return {
        "Content-Type": "application/json",
        "X-Webhook-Signature": digest,
        "x-body": raw.decode(),
    }


def _post(client: TestClient, headers: dict[str, str]) -> object:
    raw = headers.pop("x-body").encode()
    return client.post(f"/api/v1/webhooks/inbound/{SLUG}", content=raw, headers=headers)


def test_signed_webhook_is_accepted_and_stored(
    client: TestClient, webhook_tenant: dict, owner_engine
) -> None:
    body = {
        "source": "pricing-form",
        "contact_email": "lead@example.com",
        "payload": {"message": "Need a demo"},
        "dedup_key": "wh-1",
    }
    started = time.perf_counter()
    response = _post(client, _signed(body))
    elapsed = time.perf_counter() - started
    assert response.status_code == 202
    payload = response.json()
    assert payload["status"] == "received"
    assert payload["deduplicated"] is False
    # The <50 ms budget is enforced by hand against a real server (measured
    # 21-36 ms, see [[PROGRESS]]); a shared CI runner cannot hold a hard bar,
    # so a slow run is a warning, not a failure.
    if elapsed >= 0.05:
        warnings.warn(f"202 took {elapsed:.3f}s on this runner", stacklevel=2)

    with sessionmaker(bind=owner_engine, expire_on_commit=False)() as s:
        set_current_tenant(s, UUID(str(webhook_tenant["tenant_id"])))
        lead = s.scalar(select(Lead).where(Lead.dedup_key == "wh-1"))
        assert lead is not None
        assert lead.status == "received"
        assert lead.payload["message"] == "Need a demo"


def test_duplicate_webhook_is_deduplicated(
    client: TestClient, webhook_tenant: dict
) -> None:
    body = {
        "source": "pricing-form",
        "payload": {"n": 1},
        "dedup_key": "wh-dup",
    }
    first = _post(client, _signed(body))
    second = _post(client, _signed(body))
    assert first.status_code == 202
    assert second.status_code == 202
    assert second.json()["deduplicated"] is True
    assert second.json()["lead_id"] == first.json()["lead_id"]


def test_wrong_signature_is_unauthorized(
    client: TestClient, webhook_tenant: dict
) -> None:
    headers = _signed({"source": "s", "payload": {}}, secret="not-the-secret")
    response = _post(client, headers)
    assert response.status_code == 401
    assert response.json()["code"] == "UNAUTHORIZED"


def test_missing_signature_is_unauthorized(
    client: TestClient, webhook_tenant: dict
) -> None:
    headers = {
        "Content-Type": "application/json",
        "x-body": '{"source":"s","payload":{}}',
    }
    response = _post(client, headers)
    assert response.status_code == 401


def test_unknown_tenant_is_unauthorized(client: TestClient) -> None:
    body = {"source": "s", "payload": {}}
    raw = json.dumps(body).encode()
    digest = hmac.new(b"anything", raw, hashlib.sha256).hexdigest()
    response = client.post(
        "/api/v1/webhooks/inbound/no-such-tenant",
        content=raw,
        headers={"Content-Type": "application/json", "X-Webhook-Signature": digest},
    )
    assert response.status_code == 401


def test_invalid_payload_is_unprocessable(
    client: TestClient, webhook_tenant: dict
) -> None:
    headers = _signed({"source": "s"})  # payload is required
    response = _post(client, headers)
    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_ERROR"


def test_event_is_queued_after_the_response(
    client: TestClient, webhook_tenant: dict, sent_events: list[str]
) -> None:
    """The 202 comes back immediately; the send races on its own thread."""
    headers = _signed(
        {"source": "s", "payload": {}, "dedup_key": "wh-event"}, secret=SECRET
    )
    response = _post(client, headers)
    assert response.status_code == 202
    assert _wait_for_event(sent_events)
    assert sent_events == ["lead/received"]
