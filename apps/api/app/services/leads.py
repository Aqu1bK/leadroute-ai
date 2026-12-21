"""Lead services: intake orchestration and tenant-scoped reads (FR-1, FR-2).

Intake never enriches inline (FR-1): it validates the signature, drops duplicates,
stores the lead with status ``received``, commits, and returns — the caller then
emits the Inngest event after the response (decision PM-4).
"""

import hashlib
import hmac
from uuid import UUID, uuid4

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Environment
from app.db.models import Lead, LeadStatus, Tenant
from app.errors import AppException, ErrorCode
from app.repositories.leads import LeadsRepository
from app.schemas.lead import WebhookInboundRequest

_SIGNATURE_HEADER = "X-Webhook-Signature"


def _expected_signature(secret: str, raw_body: bytes) -> str:
    """Hex HMAC-SHA256 over the exact bytes the client sent (decision PM-2)."""
    return hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()


def verify_webhook_signature(
    tenant: Tenant,
    raw_body: bytes,
    signature: str | None,
    environment: Environment,
    fallback_secret: str = "",
) -> None:
    """Authenticate the webhook sender, or raise the 401 envelope.

    A tenant with a secret must present a valid HMAC signature — always. A tenant
    without one is accepted unsigned in the local environment only (FR-1's
    "optional HMAC"), optionally signed against the development fallback secret;
    anywhere else a missing secret is a 401, never a silent fallback (decision
    PM-1, tied to A24's production guard). The secret itself is never logged or
    echoed.
    """
    secret = tenant.webhook_hmac_secret or (
        fallback_secret if environment is Environment.LOCAL else None
    )
    if not secret:
        if environment is Environment.LOCAL:
            return
        raise AppException(401, ErrorCode.UNAUTHORIZED, "Webhook is not configured")
    if not signature:
        raise AppException(401, ErrorCode.UNAUTHORIZED, "Missing webhook signature")
    expected = _expected_signature(secret, raw_body)
    if not hmac.compare_digest(expected, signature):
        raise AppException(401, ErrorCode.UNAUTHORIZED, "Invalid webhook signature")


def ingest_webhook_lead(
    session: Session, tenant_id: UUID, request: WebhookInboundRequest
) -> tuple[Lead, bool]:
    """Store one lead, dropping duplicates on ``(tenant_id, dedup_key)``.

    Returns the lead and whether it was a duplicate. Two racing requests can both
    miss the pre-check; the partial unique index is the real guarantee, and the
    loser of the race re-selects and reports the existing row (decision PM-3).
    """
    repository = LeadsRepository(session)
    dedup_key = request.dedup_key or uuid4().hex

    existing = repository.get_by_dedup_key(tenant_id, dedup_key)
    if existing is not None:
        return existing, True
    try:
        lead = repository.create(
            tenant_id=tenant_id,
            source=request.source,
            status=LeadStatus.RECEIVED,
            contact_name=request.contact_name,
            contact_email=request.contact_email,
            company_name=request.company_name,
            company_size=request.company_size,
            dedup_key=dedup_key,
            payload=request.payload,
        )
        session.commit()
    except IntegrityError:
        # Lost the race: the unique index fired. Whatever is on disk is the truth.
        session.rollback()
        existing = repository.get_by_dedup_key(tenant_id, dedup_key)
        if existing is None:
            raise
        return existing, True
    return lead, False


def list_leads(
    session: Session,
    tenant_id: UUID,
    *,
    status: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[Lead], int]:
    """A page of the tenant's leads with the total count (FR-2, decision PM-6).

    Offset pagination can shift by one page when rows are inserted concurrently;
    accepted for this scale, cursor pagination is the recorded alternative.
    """
    repository = LeadsRepository(session)
    leads = repository.list(tenant_id, status=status, limit=limit, offset=offset)
    total = repository.count(tenant_id, status=status)
    return list(leads), total


def get_lead(session: Session, tenant_id: UUID, lead_id: UUID) -> Lead:
    """One lead, or the standard 404 envelope."""
    lead = LeadsRepository(session).get(tenant_id, lead_id)
    if lead is None:
        raise AppException(404, ErrorCode.NOT_FOUND, "Lead not found")
    return lead
