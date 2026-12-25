"""Scoring services: run the walk, persist the score, move the lead (Phase 7).

Same discipline as enrichment: the tenant is bound first (ADR-004), the hold
status is committed before the slow call, and a dead walk stamps terminal —
a schema walk that failed twice is permanent (the graph already retried once).
The score row carries ``model`` and ``prompt_version`` with every score —
Phase 10's regression harness keys on them. Flags travel as allowlist values
only (P7-3 amended): the model's free text never reaches routing.
"""

import json
from uuid import UUID

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.scoring_agent import PROMPT_VERSION, run_scoring_walk
from app.db.models import Enrichment, Lead, LeadStatus, ScoringResult, Tenant
from app.llm.client import LlmClient
from app.security.tenant_isolation import set_current_tenant

logger = structlog.get_logger(__name__)


def _lead_json(lead: Lead, enrichment_summary: dict[str, object] | None) -> str:
    """The bounded lead payload the model sees — typed columns plus the
    enrichment's provenance, never the raw webhook payload (it may carry
    free-form fields we do not want to hand the model)."""
    payload: dict[str, object] = {
        "contact_name": lead.contact_name,
        "contact_email": lead.contact_email,
        "company_name": lead.company_name,
        "company_size": lead.company_size,
        "source": lead.source,
    }
    if enrichment_summary is not None:
        payload["enrichment"] = enrichment_summary
    return json.dumps(payload, ensure_ascii=False)


def _enrichment_summary(session: Session, lead_id: UUID) -> dict[str, object] | None:
    """The successful enrichment's provenance, for the model's context."""
    row = session.scalars(
        select(Enrichment).where(
            Enrichment.lead_id == lead_id,
            Enrichment.status == "succeeded",
        )
    ).first()
    if row is None:
        return None
    summary: dict[str, object] = {"provider": row.provider}
    if row.confidence is not None:
        summary["confidence"] = float(row.confidence)
    if row.data is not None and "score_kind" in row.data:
        summary["score_kind"] = row.data["score_kind"]
    return summary


def run_scoring(
    session: Session, llm: LlmClient, tenant_id: UUID, lead_id: UUID
) -> str:
    """Score one enriched lead and persist the result (Phase 7 done-when)."""
    set_current_tenant(session, tenant_id)
    lead = session.get(Lead, lead_id)
    if lead is None:
        raise LookupError(f"lead {lead_id} not found in tenant {tenant_id}")
    tenant = session.get(Tenant, tenant_id)

    lead.status = LeadStatus.SCORING
    # The commit ends the transaction; the after_begin hook re-applies the GUC.
    session.commit()

    lead_json = _lead_json(
        lead,
        _enrichment_summary(session, lead.id),
    )
    output, error = run_scoring_walk(
        llm, tenant.persona if tenant is not None else None, lead_json
    )

    if output is None:
        # The walk failed twice on schema violations — permanent by design (the
        # graph's retry-once is spent). Terminal stamp: lead scoring_failed and
        # an error row carrying the reason; score/reasoning stay NULL.
        lead.status = LeadStatus.SCORING_FAILED
        session.add(
            ScoringResult(
                tenant_id=tenant_id,
                lead_id=lead.id,
                score=None,
                reasoning=None,
                flags=[],
                model=llm.model_name,
                prompt_version=PROMPT_VERSION,
                error=error,
            )
        )
        session.commit()
        logger.warning(
            "scoring stamped terminal (schema)",
            lead_id=str(lead.id),
            error=error,
        )
        return str(lead.status)

    lead.status = LeadStatus.SCORED
    session.add(
        ScoringResult(
            tenant_id=tenant_id,
            lead_id=lead.id,
            score=output.score,
            reasoning=output.reasoning,
            flags=list(output.flags),
            model=llm.model_name,
            prompt_version=PROMPT_VERSION,
            error=None,
        )
    )
    session.commit()
    logger.info(
        "scoring finished",
        lead_id=str(lead.id),
        score=output.score,
        flags=list(output.flags),
        model=llm.model_name,
        prompt_version=PROMPT_VERSION,
    )
    return str(lead.status)
