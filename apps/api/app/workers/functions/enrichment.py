"""The enrichment function: one ``lead/received`` event → waterfall → persisted
attempts (build plan Phase 6; replaces the Phase 5 stub).
"""

import uuid

import structlog
from inngest import ContextSync, TriggerEvent

from app.config import get_settings
from app.db.dependencies import open_session
from app.providers.apollo import ApolloProvider
from app.providers.base import EnrichmentProvider
from app.providers.hunter import HunterProvider
from app.providers.tavily import TavilyProvider
from app.services.enrichment import run_enrichment
from app.workers.inngest import EVENT_LEAD_RECEIVED, inngest_client

logger = structlog.get_logger(__name__)


@inngest_client.create_function(
    fn_id="enrich-lead",
    trigger=TriggerEvent(event=EVENT_LEAD_RECEIVED),
)
def enrich_lead(ctx: ContextSync) -> None:
    """Run the waterfall for the lead named in the event (FR-3)."""
    data = ctx.event.data
    tenant_id = uuid.UUID(str(data["tenant_id"]))
    lead_id = uuid.UUID(str(data["lead_id"]))

    settings = get_settings()
    providers: list[EnrichmentProvider] = [
        ApolloProvider(settings),
        HunterProvider(settings),
        TavilyProvider(settings),
    ]
    with open_session(settings) as session:
        status = run_enrichment(session, providers, tenant_id, lead_id)
    logger.info("enrichment function finished", lead_id=str(lead_id), status=status)
