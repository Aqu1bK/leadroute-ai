"""The enrichment function: one ``lead/received`` event → waterfall → persisted
attempts (build plan Phase 6; replaces the Phase 5 stub).

The E-2 amendment (2026-12-24): a run that raises must never leave the lead
unstamped. Errors are classified — 4xx (bad key, bad request) are non-retryable
and stamp the lead terminal immediately; 5xx and transport errors are retryable
and re-raised for Inngest to retry, stamping terminal on the final attempt. A
crashed process cannot stamp at all, so the re-drive sweeper also covers stale
``enriching`` leads (it re-drives them the same way it re-drives ``received``).
"""

import uuid
from typing import Any
from uuid import UUID

import structlog
from inngest import ContextSync, TriggerEvent

from app.config import Settings, get_settings
from app.db.dependencies import open_session
from app.db.models import Enrichment, Lead, LeadStatus
from app.providers.apollo import ApolloProvider
from app.providers.base import EnrichmentProvider, is_retryable_provider_error
from app.providers.hunter import HunterProvider
from app.providers.tavily import TavilyProvider
from app.security.tenant_isolation import set_current_tenant
from app.services.enrichment import run_enrichment
from app.workers.inngest import EVENT_LEAD_RECEIVED, inngest_client

logger = structlog.get_logger(__name__)

# Where a provider's API lives — used to attribute a stamped error row to the
# provider that raised. httpx exceptions carry the request that failed.
_API_HOSTS = {
    "api.apollo.io": "apollo",
    "api.hunter.io": "hunter",
    "api.tavily.com": "tavily",
}


def _provider_from_exception(exc: BaseException) -> str:
    """Name the provider whose request raised, or ``unknown``."""
    request = getattr(exc, "request", None)
    host = getattr(getattr(request, "url", None), "host", None)
    return _API_HOSTS.get(str(host), "unknown")


def stamp_enrichment_failure(
    settings: Settings,
    tenant_id: UUID,
    lead_id: UUID,
    exc: BaseException,
    *,
    retryable: bool,
) -> str:
    """Terminal stamp for a run that died: lead → ``enrichment_failed`` plus an
    ``error`` enrichment row carrying the reason (E-2: no lead may end a run
    without a terminal stamp). Opens its own session — the caller's session is
    dead by the time the exception surfaces.
    """
    with open_session(settings) as session:
        set_current_tenant(session, tenant_id)
        lead = session.get(Lead, lead_id)
        if lead is None:
            logger.error("enrichment stamp skipped; lead missing", lead_id=str(lead_id))
            return "lead_missing"
        lead.status = LeadStatus.ENRICHMENT_FAILED
        session.add(
            Enrichment(
                tenant_id=tenant_id,
                lead_id=lead_id,
                provider=_provider_from_exception(exc),
                status="error",
                error=f"{type(exc).__name__}: {exc}",
                data={"retryable": retryable},
            )
        )
        session.commit()
    logger.info(
        "enrichment stamped terminal",
        lead_id=str(lead_id),
        provider=_provider_from_exception(exc),
        retryable=retryable,
        error=f"{type(exc).__name__}",
    )
    return str(LeadStatus.ENRICHMENT_FAILED)


def _enrichment_job(
    event_data: dict[str, Any],
    *,
    attempt: int,
    providers: list[EnrichmentProvider] | None = None,
) -> str:
    """The job body, split from the Inngest wrapper so tests can drive it with
    plain dicts and attempt numbers (no SDK context objects needed).
    """
    tenant_id = uuid.UUID(str(event_data["tenant_id"]))
    lead_id = uuid.UUID(str(event_data["lead_id"]))
    settings = get_settings()
    if providers is None:
        providers = [
            ApolloProvider(settings),
            HunterProvider(settings),
            TavilyProvider(settings),
        ]
    try:
        with open_session(settings) as session:
            return run_enrichment(session, providers, tenant_id, lead_id)
    except Exception as exc:
        retryable = is_retryable_provider_error(exc)
        if retryable and attempt + 1 < settings.enrichment_max_attempts:
            logger.warning(
                "enrichment failed retryably; re-raising for Inngest",
                lead_id=str(lead_id),
                attempt=attempt,
                error=f"{type(exc).__name__}: {exc}",
            )
            raise
        # Non-retryable (4xx, bad key, a bug) — or the final attempt: stamp
        # terminal and end the function successfully so Inngest stops.
        return stamp_enrichment_failure(
            settings, tenant_id, lead_id, exc, retryable=retryable
        )


@inngest_client.create_function(
    fn_id="enrich-lead",
    trigger=TriggerEvent(event=EVENT_LEAD_RECEIVED),
)
def enrich_lead(ctx: ContextSync) -> str:
    """Run the waterfall for the lead named in the event (FR-3), stamping the
    lead terminal when the run dies (E-2 amendment)."""
    status = _enrichment_job(dict(ctx.event.data), attempt=ctx.attempt)
    logger.info("enrichment function finished", status=status)
    return status
