"""Enrichment services: run the waterfall, persist attempts, move the lead (FR-4).

Idempotency (Phase 7 entry blocker B1): a retry re-runs the whole waterfall —
LangGraph's fault-tolerance doc: "a retry re-runs the entire node function from
the start" and side effects "outside that boundary" must be made idempotent by
application code. Here that means a provider with a completed attempt row for
the lead is never called (or re-billed) again, and rows are upserted on the
natural key so a racing retry updates instead of duplicating.
"""

from datetime import UTC, datetime
from uuid import UUID

import structlog
from sqlalchemy.orm import Session

from app.agents.enrichment_agent import build_enrichment_graph
from app.db.models import Lead, LeadStatus
from app.providers.base import EnrichmentProvider
from app.repositories.enrichments import EnrichmentsRepository
from app.schemas.enrichment import ProviderOutcome
from app.security.tenant_isolation import set_current_tenant
from app.workers.inngest import queue_lead_enriched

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
    Providers the lead has already been through (a completed row each) are
    skipped: the retry re-runs the waterfall, but the paid calls are once per
    lead (B1).
    """
    set_current_tenant(session, tenant_id)
    lead = session.get(Lead, lead_id)
    if lead is None:
        raise LookupError(f"lead {lead_id} not found in tenant {tenant_id}")

    lead.status = LeadStatus.ENRICHING
    # The commit ends the transaction and with it the tenant GUC (is_local=true
    # is per-transaction by design — pooled connections must not carry tenants).
    # The after_begin hook in app.security.tenant_isolation re-applies the
    # binding on the next transaction automatically; this service once lost it
    # here and violated RLS on the application role (invisible in owner-run
    # tests, which BYPASSRLS — the D-4 lesson, again).
    session.commit()

    repository = EnrichmentsRepository(session)
    attempted = repository.attempted_providers(tenant_id, lead.id)
    remaining = [provider for provider in providers if provider.name not in attempted]

    def record_attempt(
        provider: EnrichmentProvider, outcome: ProviderOutcome | None
    ) -> None:
        """Persist one attempt the moment its call returns (B1): a later node's
        exception must not lose the attempt the lead already paid for."""
        # Credits come from the provider's own last-call count, not the outcome: a
        # miss has no outcome, but the call it made still spent credits.
        credits_spent = provider.credits_spent_last_call()
        # P6-3 (amended): the provider's raw score, scale and score-kind are
        # persisted inside `data` beside the derived confidence — the scales are
        # not comparable and must never be merged.
        payload = dict(outcome.data) if outcome is not None else {}
        if outcome is not None:
            payload["raw_score"] = outcome.raw_score
            payload["score_kind"] = outcome.score_kind
        payload["credits_spent"] = credits_spent
        # The upsert merges this element into data['attempts'] — the row keeps
        # every attempt's cost and outcome, not just the latest.
        payload["attempts"] = [
            {
                "at": datetime.now(UTC).isoformat(timespec="seconds"),
                "status": "succeeded"
                if outcome is not None and outcome.usable
                else "no_usable_data",
                "credits_spent": credits_spent,
            }
        ]
        repository.upsert(
            tenant_id=tenant_id,
            lead_id=lead.id,
            provider=provider.name,
            status="succeeded"
            if outcome is not None and outcome.usable
            else "no_usable_data",
            confidence=outcome.confidence if outcome is not None else None,
            data=payload,
        )
        # Commit now, not with the run: a later node's exception unwinds the
        # session and would roll the attempt back — the lead paid for it, so it
        # must survive. (The tenant GUC survives commits on its own: the
        # after_begin hook re-applies it.)
        session.commit()
        logger.info(
            "enrichment credits",
            provider=provider.name,
            lead_id=str(lead.id),
            credits_spent=credits_spent,
        )

    outcome = None
    if remaining:
        graph = build_enrichment_graph(remaining, on_attempt=record_attempt)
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

    # A prior run's usable result counts even when this run's remaining providers
    # all missed — the lead is enriched once any usable row exists.
    lead.status = (
        LeadStatus.ENRICHED
        if (outcome is not None and outcome.usable)
        or repository.has_usable_result(tenant_id, lead.id)
        else LeadStatus.ENRICHMENT_FAILED
    )
    session.commit()
    logger.info(
        "enrichment finished",
        lead_id=str(lead.id),
        provider=outcome.provider if outcome is not None else None,
        skipped=sorted(attempted),
        status=str(lead.status),
    )
    if lead.status == LeadStatus.ENRICHED:
        # P7-6: an enriched lead triggers scoring — same fire-and-forget send
        # as intake (ADR-009's recorded gap; lost events are the Phase 8/12
        # sweeper/outbox item, not silently ignored).
        queue_lead_enriched(lead.id, tenant_id)
    return str(lead.status)
