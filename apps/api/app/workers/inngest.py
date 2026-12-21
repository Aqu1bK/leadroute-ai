"""The Inngest client and the post-response event send (decision PM-4).

The send runs on a daemon thread with its own event loop, started *before* the 202
is returned, so the latency budget holds and a down Inngest dev server cannot fail
the request.

Why a thread and not ``BackgroundTasks``: inside Starlette's middleware stack,
``call_next`` does not return until background tasks finish, so a failing send
blocked the response for seconds — observed with the server's own access log
(18.6 s / 3.3 s / 3.6 s for three 202s, 2026-12-21). The trade-off is recorded in
ADR-009: a crash between the 202 and the send loses the event; the re-drive/
transactional-outbox decision is a Phase 6/12 item. A failed send is logged with
the lead id and never turns the request into a 500.
"""

import asyncio
import threading
from uuid import UUID

import structlog
from inngest import Event, Inngest

logger = structlog.get_logger(__name__)

# Dev-server mode: an explicit False, because a None resolves to Cloud mode, whose
# handler demands a signing key at import (verified against the 0.5.21 source).
# Production flips this to True and sets INNGEST_SIGNING_KEY / INNGEST_EVENT_KEY
# (Phase 12 runbook).
inngest_client = Inngest(app_id="leadroute-ai", is_production=False)

EVENT_LEAD_RECEIVED = "lead/received"


def queue_lead_received(lead_id: UUID, tenant_id: UUID, dedup_key: str | None) -> None:
    """Start the ``lead/received`` send on a daemon thread; never blocks."""
    threading.Thread(
        target=_send_lead_received,
        args=(lead_id, tenant_id, dedup_key),
        name="inngest-lead-received-send",
        daemon=True,
    ).start()


def _send_lead_received(lead_id: UUID, tenant_id: UUID, dedup_key: str | None) -> None:
    """Run the async send on this thread's own event loop; failures are logged."""
    try:
        asyncio.run(_send(lead_id, tenant_id, dedup_key))
    except Exception as error:  # noqa: BLE001 — the request is already answered
        logger.warning(
            "lead/received send failed; the event must be re-driven",
            lead_id=str(lead_id),
            error=type(error).__name__,
        )


async def _send(lead_id: UUID, tenant_id: UUID, dedup_key: str | None) -> None:
    await inngest_client.send(
        Event(
            name=EVENT_LEAD_RECEIVED,
            data={
                "lead_id": str(lead_id),
                "tenant_id": str(tenant_id),
                "dedup_key": dedup_key,
            },
        )
    )
    logger.info("lead/received sent", lead_id=str(lead_id))
