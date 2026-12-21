"""Request and response models for intake and lead reading (Phase 5).

Validation is deliberately light here: the payload is the tenant's own form data and
is stored as sent (ADR-006). Typed columns are normalised by the *service* mapping,
not by rejecting unusual shapes at the boundary.
"""

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field


class WebhookInboundRequest(BaseModel):
    """One inbound lead submission (FR-1).

    ``dedup_key`` is optional: without it the lead can never deduplicate, so intake
    generates a random one. The raw form payload travels in ``payload`` verbatim.
    """

    source: str = Field(min_length=1, max_length=64)
    contact_name: str | None = Field(default=None, max_length=255)
    contact_email: str | None = Field(default=None, max_length=255)
    company_name: str | None = Field(default=None, max_length=255)
    company_size: int | None = Field(default=None, ge=0)
    dedup_key: str | None = Field(default=None, max_length=255)
    payload: dict[str, Any]


class WebhookInboundResponse(BaseModel):
    """202 body (FR-1): the lead id, its status, and whether this was a duplicate."""

    lead_id: UUID
    status: str
    deduplicated: bool


class LeadResponse(BaseModel):
    """One lead, including the raw payload (FR-2)."""

    id: UUID
    tenant_id: UUID
    source: str
    status: str
    contact_name: str | None
    contact_email: str | None
    company_name: str | None
    company_size: int | None
    dedup_key: str | None
    payload: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class LeadListResponse(BaseModel):
    """A page of leads (FR-2): newest first."""

    items: list[LeadResponse]
    total: int
    limit: int
    offset: int
