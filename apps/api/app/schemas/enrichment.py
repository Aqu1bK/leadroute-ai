"""Provider outcome and lead-field models for enrichment (Phase 6)."""

from typing import Any
from uuid import UUID

from pydantic import BaseModel


class LeadFields(BaseModel):
    """The normalized lead fields the providers match on (FR-3)."""

    lead_id: UUID
    tenant_id: UUID
    contact_name: str | None
    contact_email: str | None
    company_name: str | None
    company_size: int | None
    source: str


class ProviderOutcome(BaseModel):
    """One provider's normalized result (decision P6-3, amended).

    ``confidence`` is derived by the provider's documented rule in
    ``app/providers/base.py`` — raw provider scores are never collapsed into it
    directly: ``raw_score``/``score_kind`` keep the provider's own scale and
    meaning alongside (Hunter scores email correctness 0-100; Tavily scores
    search relevance 0-1; Apollo reports a match_confidence label).
    """

    provider: str
    usable: bool
    data: dict[str, Any]
    confidence: float | None = None
    raw_score: str | None = None
    score_kind: str | None = None
    credits_spent: int = 0
