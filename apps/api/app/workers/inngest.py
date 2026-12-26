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
from datetime import UTC, datetime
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
# Emitted after a successful enrichment (P7-6); the scoring function consumes it.
EVENT_LEAD_ENRICHED = "lead/enriched"


def queue_lead_received(lead_id: UUID, tenant_id: UUID, dedup_key: str | None) -> None:
    """Start the ``lead/received`` send on a daemon thread; never blocks."""
    threading.Thread(
        target=_send_lead_received,
        args=(lead_id, tenant_id, dedup_key),
        name="inngest-lead-received-send",
        daemon=True,
    ).start()


def queue_lead_enriched(lead_id: UUID, tenant_id: UUID) -> None:
    """Start the ``lead/enriched`` send on a daemon thread; never blocks.

    Same fire-and-forget gap as intake (ADR-009): a lost send means a lead that
    is enriched but never scored — the sweeper/outbox decision is recorded as a
    Phase 8/12 item, not silently ignored.
    """
    threading.Thread(
        target=_send_lead_enriched,
        args=(lead_id, tenant_id),
        name="inngest-lead-enriched-send",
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


def _send_lead_enriched(lead_id: UUID, tenant_id: UUID) -> None:
    try:
        asyncio.run(_send_enriched(lead_id, tenant_id))
    except Exception as error:  # noqa: BLE001 — the run is already committed
        logger.warning(
            "lead/enriched send failed; the lead is enriched but never scored",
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


async def _send_enriched(lead_id: UUID, tenant_id: UUID) -> None:
    await inngest_client.send(
        Event(
            name=EVENT_LEAD_ENRICHED,
            data={"lead_id": str(lead_id), "tenant_id": str(tenant_id)},
        )
    )
    logger.info("lead/enriched sent", lead_id=str(lead_id))


def send_lead_enriched_at(lead_id: UUID, tenant_id: UUID, when: datetime) -> None:
    """Re-emit ``lead/enriched`` scheduled for ``when`` — and WAIT for the send.

    A future ``ts`` (Unix milliseconds) makes Inngest start the function at that
    time: "A future timestamp can schedule when event-triggered functions start"
    (Inngest event-payload docs — confirmed via the docs' search index on
    2026-12-26; direct fetch failed, see RESEARCH_LOG for the provenance). The
    run it starts is a NEW one, and attempts are per-run — so, by that inference,
    a full attempt budget — which is what a spent daily budget needs, since
    RetryAfterError only delays the next attempt and adds none.

    Unlike the intake sends this is awaited, not fire-and-forget: a lost
    reschedule would strand a lead with no run and no future, so a failure must
    surface to the caller (the run fails, Inngest retries it, and the reschedule
    is attempted again). No ``id`` is set, so it is never deduplicated against
    the event that triggered the current run.
    """
    asyncio.run(_send_enriched_at(lead_id, tenant_id, when))


async def _send_enriched_at(lead_id: UUID, tenant_id: UUID, when: datetime) -> None:
    when = when if when.tzinfo is not None else when.replace(tzinfo=UTC)
    await inngest_client.send(
        Event(
            name=EVENT_LEAD_ENRICHED,
            data={"lead_id": str(lead_id), "tenant_id": str(tenant_id)},
            ts=int(when.timestamp() * 1000),
        )
    )
    logger.info("lead/enriched scheduled", lead_id=str(lead_id), at=when.isoformat())
