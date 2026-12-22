"""The bounded re-drive sweeper (ADR-009 item, user pre-decision 2026-12-22).

Leads can sit in ``received`` forever when the Phase 5 delivery gap fires (the
``lead/received`` send is at-most-once). This cron-triggered function re-drives
them: it re-sends the event for stale leads, bounded to ``redrive_max_leads`` per
fire, older than ``redrive_min_age_minutes`` so in-flight intake is never
re-driven.

Cron functions receive no lead event — the trigger is a scheduled tick — so the
sweeper queries the database itself and re-emits the events through the same
daemon-thread queue intake uses. Overlapping cron fires are deduplicated by
Inngest.
"""

from datetime import UTC, datetime, timedelta

import structlog
from inngest import ContextSync, TriggerCron
from sqlalchemy import select

from app.config import get_settings
from app.db.dependencies import open_owner_session
from app.db.models import Lead, LeadStatus, Tenant
from app.security.tenant_isolation import set_current_tenant
from app.workers.inngest import inngest_client, queue_lead_received

logger = structlog.get_logger(__name__)


@inngest_client.create_function(
    fn_id="redrive-stale-received",
    trigger=TriggerCron(cron="*/15 * * * *"),
)
def redrive_stale_received(ctx: ContextSync) -> dict[str, int]:
    """Re-drive stale ``received`` leads, bounded (ADR-009 item, PM-4 gap)."""
    settings = get_settings()
    cutoff = datetime.now(UTC) - timedelta(minutes=settings.redrive_min_age_minutes)
    re_driven = 0
    # The sweep is administrative: it runs through the administrative connection
    # (owner_database_url) so FORCE row-level security cannot hide tenants from
    # it, and it binds each tenant's setting before touching that tenant's rows —
    # the seed's proven pattern (docs/adr/ADR-004).
    with open_owner_session(settings) as session:
        tenant_ids = session.scalars(select(Tenant.id)).all()
        for tenant_id in tenant_ids:
            if re_driven >= settings.redrive_max_leads:
                break
            set_current_tenant(session, tenant_id)
            stale_ids = session.scalars(
                select(Lead.id).where(
                    Lead.tenant_id == tenant_id,
                    Lead.status == LeadStatus.RECEIVED,
                    Lead.updated_at < cutoff,
                )
            ).all()
            for lead_id in stale_ids:
                if re_driven >= settings.redrive_max_leads:
                    break
                queue_lead_received(lead_id, tenant_id, None)
                re_driven += 1
        session.commit()
    logger.info("re-drive sweep finished", re_driven=re_driven)
    return {"re_driven": re_driven}
