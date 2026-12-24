"""Enrichment services: run the waterfall, persist attempts, move the lead (FR-4)."""

from uuid import UUID

import structlog
from sqlalchemy.orm import Session

from app.agents.enrichment_agent import build_enrichment_graph
from app.db.models import Lead, LeadStatus
from app.providers.base import EnrichmentProvider
from app.repositories.enrichments import EnrichmentsRepository
from app.security.tenant_isolation import set_current_tenant

logger = structlog.get_logger(__name__)


def run_enrichment(
    session: Session,
    providers: list[EnrichmentProvider],
    tenant_id: UUID,
    lead_id: UUID,
) -> str:
    """Run the waterfall for one lead and persist every provider attempt (FR-4).

    The tenant is bound first (ADR-004), so the lead read and the enrichment rows
    are tenant-scoped by both the repository filter and row-level security.
    """
    set_current_tenant(session, tenant_id)
    lead = session.get(Lead, lead_id)
    if lead is None:
        raise LookupError(f"lead {lead_id} not found in tenant {tenant_id}")

    lead.status = LeadStatus.ENRICHING
    session.commit()

    graph = build_enrichment_graph(providers)
    state = graph.invoke(
        {
            "attempts": [],
            "outcome": None,
            "lead": {
                "lead_id": lead.id,
                "tenant_id": lead.tenant_id,
                "contact_name": lead.contact_name,
                "contact_email": lead.contact_email,
                "company_name": lead.company_name,
                "company_size": lead.company_size,
                "source": lead.source,
            },
        }
    )
    outcome = state.get("outcome")

    repository = EnrichmentsRepository(session)
    by_name = {provider.name: provider for provider in providers}
    for name in state.get("attempts", []):
        attempted = (
            outcome if outcome is not None and outcome.provider == name else None
        )
        # Credits come from the provider's own last-call count, not the outcome: a
        # miss has no outcome, but the call it made still spent credits.
        credits_spent = by_name[name].credits_spent_last_call()
        # P6-3 (amended): the provider's raw score, scale and score-kind are
        # persisted inside `data` beside the derived confidence — the scales are
        # not comparable and must never be merged.
        payload = dict(attempted.data) if attempted is not None else {}
        if attempted is not None:
            payload["raw_score"] = attempted.raw_score
            payload["score_kind"] = attempted.score_kind
        payload["credits_spent"] = credits_spent
        repository.create(
            tenant_id=tenant_id,
            lead_id=lead.id,
            provider=name,
            status="succeeded"
            if attempted is not None and attempted.usable
            else "no_usable_data",
            confidence=attempted.confidence if attempted is not None else None,
            data=payload,
        )
        logger.info(
            "enrichment credits",
            provider=name,
            lead_id=str(lead.id),
            credits_spent=credits_spent,
        )

    lead.status = (
        LeadStatus.ENRICHED
        if outcome is not None and outcome.usable
        else LeadStatus.ENRICHMENT_FAILED
    )
    session.commit()
    logger.info(
        "enrichment finished",
        lead_id=str(lead.id),
        provider=outcome.provider if outcome is not None else None,
        status=str(lead.status),
    )
    return str(lead.status)
