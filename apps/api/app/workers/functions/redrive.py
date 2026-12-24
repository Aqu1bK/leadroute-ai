"""The bounded re-drive sweeper (ADR-009 item, user pre-decision 2026-12-22).

Leads can sit in ``received`` forever when the Phase 5 delivery gap fires (the
``lead/received`` send is at-most-once), and in ``enriching`` when the worker
crashed mid-run — a dead process writes no terminal stamp, so the enrichment
function's error handling cannot save it (the E-2 amendment, 2026-12-24). This
cron-triggered function re-drives both: it re-sends the event for stale leads,
bounded to ``redrive_max_leads`` per fire, older than ``redrive_min_age_minutes``
so in-flight work is never re-driven.

Cron functions receive no lead event — the trigger is a scheduled tick — so the
sweeper queries the database itself and re-emits the events through the same
daemon-thread queue intake uses. Overlapping cron fires are deduplicated by
Inngest.
"""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID

import structlog
from inngest import ContextSync, TriggerCron
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.dependencies import open_owner_session
from app.db.models import Lead, LeadStatus, Tenant
from app.security.tenant_isolation import set_current_tenant
from app.workers.inngest import inngest_client, queue_lead_received

logger = structlog.get_logger(__name__)

# The statuses a lead can be left stuck in. ``enriching`` is a hold, not a
# terminal state — a lead sitting there past the age threshold is a dead run.
SWEPT_STATUSES = (LeadStatus.RECEIVED, LeadStatus.ENRICHING)


def sweep_stale_received(
    session: Session,
    *,
    now: datetime,
    max_leads: int,
    min_age_minutes: int,
    send: Callable[[UUID, UUID, str | None], None],
) -> list[UUID]:
    """Re-drive stale ``received`` and ``enriching`` leads; returns the ids
    re-driven.

    Cron functions receive no event argument (decision P6-6 addition): the tick
    is a clock, so the sweep takes its bounds and its send callback explicitly.
    Bounded to ``max_leads``; only leads older than ``min_age_minutes`` qualify.
    """
    cutoff = now - timedelta(minutes=min_age_minutes)
    re_driven: list[UUID] = []
    tenant_ids = session.scalars(select(Tenant.id)).all()
    for tenant_id in tenant_ids:
        if len(re_driven) >= max_leads:
            break
        set_current_tenant(session, tenant_id)
        stale_ids = session.scalars(
            select(Lead.id).where(
                Lead.tenant_id == tenant_id,
                Lead.status.in_(SWEPT_STATUSES),
                Lead.updated_at < cutoff,
            )
        ).all()
        for lead_id in stale_ids:
            if len(re_driven) >= max_leads:
                break
            send(lead_id, tenant_id, None)
            re_driven.append(lead_id)
    return re_driven


@inngest_client.create_function(
    fn_id="redrive-stale-received",
    trigger=TriggerCron(cron="*/15 * * * *"),
)
def redrive_stale_received(ctx: ContextSync) -> dict[str, int]:
    """The cron wrapper: bounds from Settings, sends via the event queue."""
    settings = get_settings()
    with open_owner_session(settings) as session:
        re_driven = sweep_stale_received(
            session,
            now=datetime.now(UTC),
            max_leads=settings.redrive_max_leads,
            min_age_minutes=settings.redrive_min_age_minutes,
            send=lambda lead_id, tenant_id, dedup_key: queue_lead_received(
                lead_id, tenant_id, dedup_key
            ),
        )
    logger.info("re-drive sweep finished", re_driven=len(re_driven))
    return {"re_driven": len(re_driven)}
