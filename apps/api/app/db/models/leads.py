"""The lead pipeline tables: leads, enrichments, scoring results.

``leads.payload`` is ``jsonb`` per docs/adr/ADR-006 — the validated submission kept as
it was sent — beside a small set of typed columns that rules and scoring read (email,
company name, company size). ``enrichments`` and ``scoring_results`` are tenant-scoped
by their own ``tenant_id`` column, not only through the lead, so their policies are
self-contained.
"""

from decimal import Decimal
from enum import StrEnum
from typing import Any
from uuid import UUID

from sqlalchemy import ForeignKey, Index, Integer, Numeric, String, Text, Uuid, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.models.base import Base, TimestampMixin


class LeadStatus(StrEnum):
    """Where a lead stands in the pipeline. Extended by later phases.

    ``RECEIVED`` is the intake status the product contract mandates (FR-1: the lead is
    "stored with status `received`" and nothing enriches inline). Phase 6 added the
    enrichment states; Phase 7 the scoring states — same hold/terminal shape, and the
    E-2 stamp/classify/sweep pattern applies to scoring runs.
    """

    RECEIVED = "received"
    ENRICHING = "enriching"
    ENRICHED = "enriched"
    ENRICHMENT_FAILED = "enrichment_failed"
    SCORING = "scoring"
    SCORED = "scored"
    SCORING_FAILED = "scoring_failed"


class Lead(TimestampMixin, Base):
    """One inbound lead, as stored at intake (Phase 5 owns the endpoint)."""

    __tablename__ = "leads"
    __table_args__ = (
        # Intake idempotency (Phase 5): the same webhook payload arriving twice
        # dedupes on (tenant_id, dedup_key). Partial: a lead without a dedup key is
        # never unique.
        Index(
            "uq_leads_tenant_dedup_key",
            "tenant_id",
            "dedup_key",
            unique=True,
            postgresql_where=text("dedup_key IS NOT NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid, primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=LeadStatus.RECEIVED
    )
    contact_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    contact_email: Mapped[str | None] = mapped_column(
        String(255), nullable=True, index=True
    )
    company_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    company_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    dedup_key: Mapped[str | None] = mapped_column(String(255), nullable=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)


class Enrichment(TimestampMixin, Base):
    """One enrichment attempt by one provider (Phase 6), kept per attempt.

    The natural key (tenant_id, lead_id, provider) is the paid-side-effect
    idempotency guarantee (Phase 7 entry blocker B1): a retry re-runs the
    waterfall from the start, so the database — not the application — decides
    that one provider is attempted once per lead.
    """

    __tablename__ = "enrichments"
    __table_args__ = (
        Index(
            "uq_enrichments_tenant_lead_provider",
            "tenant_id",
            "lead_id",
            "provider",
            unique=True,
        ),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid, primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    lead_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("leads.id", ondelete="CASCADE"), nullable=False, index=True
    )
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 4), nullable=True)
    data: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)


class ScoringResult(TimestampMixin, Base):
    """One LLM intent-scoring outcome (Phase 7); the plan stores versions of these.

    Successful rows carry ``score``/``reasoning``; a dead run's terminal stamp
    (the E-2 pattern) inserts a row with ``error`` set and ``score``/``reasoning``
    NULL (migration 0006 relaxed them) — flags remain the allowlisted vocabulary
    only, so no free-form text reaches routing (P7-3 amended).
    """

    __tablename__ = "scoring_results"

    id: Mapped[UUID] = mapped_column(
        Uuid, primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    lead_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("leads.id", ondelete="CASCADE"), nullable=False, index=True
    )
    score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    reasoning: Mapped[str | None] = mapped_column(Text, nullable=True)
    flags: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    model: Mapped[str] = mapped_column(String(128), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(32), nullable=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
