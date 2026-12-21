"""The enrichment function — a stub in Phase 5 (build plan).

Phase 6 replaces the body with the real waterfall; the trigger and registration
are the part that matters now: one ``lead/received`` event drives exactly one run.
"""

import structlog
from inngest import ContextSync, TriggerEvent

from app.workers.inngest import EVENT_LEAD_RECEIVED, inngest_client

logger = structlog.get_logger(__name__)


@inngest_client.create_function(
    fn_id="enrichment-stub",
    trigger=TriggerEvent(event=EVENT_LEAD_RECEIVED),
)
def enrichment_stub(ctx: ContextSync) -> None:
    """Log the event and do nothing else (build plan: 'Stub enrichment function')."""
    logger.info(
        "enrichment stub received lead",
        lead_id=str(ctx.event.data.get("lead_id")),
    )
