"""The inbound webhook: authenticate, validate, store, queue the event (FR-1)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request

from app.config import Settings, get_app_settings
from app.db.dependencies import DbSession
from app.errors import AppException, ErrorCode
from app.repositories.tenants import TenantsRepository
from app.schemas.lead import WebhookInboundRequest, WebhookInboundResponse
from app.security.tenant_isolation import (
    set_current_tenant,
    set_current_tenant_slug,
)
from app.services.leads import ingest_webhook_lead, verify_webhook_signature
from app.workers.inngest import queue_lead_received

router = APIRouter(tags=["webhooks"])


async def raw_body(request: Request) -> bytes:
    """The exact bytes the client sent — the HMAC covers them, not a re-encoding.

    An async dependency, so the sync route (decision D-3) still gets the raw body:
    FastAPI reads and caches it once for both this dependency and the Pydantic
    model.
    """
    return await request.body()


@router.post(
    "/webhooks/inbound/{tenant_slug}",
    status_code=202,
    response_model=WebhookInboundResponse,
)
def inbound(
    tenant_slug: str,
    request: WebhookInboundRequest,
    db: DbSession,
    settings: Annotated[Settings, Depends(get_app_settings)],
    body: Annotated[bytes, Depends(raw_body)],
    x_webhook_signature: Annotated[str | None, Header()] = None,
) -> WebhookInboundResponse:
    """Receive one lead for the tenant named in the path (FR-1).

    The order serves the latency budget: authenticate, one insert, commit, 202 —
    the Inngest send is queued for after the response (decision PM-4).
    """
    # Identity before tenant, webhook edition: the slug is bound so the policy's
    # slug disjunct (migration 0004) admits the row for this lookup. The signature
    # check after the lookup is what authenticates the caller.
    set_current_tenant_slug(db, tenant_slug)
    tenant = TenantsRepository(db).get_by_slug(tenant_slug)
    if tenant is None:
        # Uniform with a bad signature on purpose: no information about which
        # tenant slugs exist.
        raise AppException(401, ErrorCode.UNAUTHORIZED, "Unknown webhook tenant")
    verify_webhook_signature(
        tenant,
        body,
        x_webhook_signature,
        settings.environment,
        fallback_secret=settings.webhook_hmac_secret,
    )
    # From here on the request is authenticated: bind the tenant id so every
    # subsequent query in the transaction is tenant-scoped (docs/adr/ADR-004).
    set_current_tenant(db, tenant.id)
    lead, deduplicated = ingest_webhook_lead(db, tenant.id, request)
    queue_lead_received(lead.id, tenant.id, lead.dedup_key)
    return WebhookInboundResponse(
        lead_id=lead.id, status=lead.status, deduplicated=deduplicated
    )
