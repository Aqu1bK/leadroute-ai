"""Re-drive sweeper tests (ADR-009 item, decision P6-6).

Only stale `received` leads past the age threshold are re-driven, bounded per
fire; the cron wrapper takes no event argument.
"""

import inspect
from datetime import UTC, datetime
from uuid import UUID

from app.workers.functions.redrive import sweep_stale_received
from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker


def _age_all(session: Session, hours: float) -> None:
    """Age every lead, so the sweeps below have stale rows to find."""
    session.execute(
        text(
            "UPDATE leads SET updated_at = "
            "now() - make_interval(hours => cast(:h AS int))"
        ),
        {"h": hours},
    )
    session.commit()


def test_signature_takes_no_event_argument() -> None:
    """Decision P6-6 addition: the cron tick carries no payload — the sweep's
    signature has bounds and a send callback, never an event."""
    params = inspect.signature(sweep_stale_received).parameters
    assert set(params) == {"session", "now", "max_leads", "min_age_minutes", "send"}


def test_stale_leads_are_re_driven(owner_engine, isolated_tenants) -> None:
    sent: list[UUID] = []
    factory = sessionmaker(bind=owner_engine, expire_on_commit=False)
    with factory() as session:
        _age_all(session, hours=1.0)
        re_driven = sweep_stale_received(
            session,
            now=datetime.now(UTC),
            max_leads=25,
            min_age_minutes=10,
            send=lambda lead_id, tenant_id, key: sent.append((lead_id, tenant_id)),
        )
        session.commit()
    assert len(re_driven) == 2  # both tenants' leads are past the threshold


def test_fresh_leads_are_never_re_driven(owner_engine, isolated_tenants) -> None:
    sent: list[UUID] = []
    factory = sessionmaker(bind=owner_engine, expire_on_commit=False)
    with factory() as session:
        sweep_stale_received(
            session,
            now=datetime.now(UTC),
            max_leads=25,
            min_age_minutes=10,
            send=lambda lead_id, tenant_id, key: sent.append(lead_id),
        )
        session.commit()
    assert sent == []  # leads are seconds old: nothing past the age threshold


def test_sweep_is_bounded_to_max_leads(owner_engine, isolated_tenants) -> None:
    sent: list[UUID] = []
    factory = sessionmaker(bind=owner_engine, expire_on_commit=False)
    with factory() as session:
        _age_all(session, hours=1.0)
        re_driven = sweep_stale_received(
            session,
            now=datetime.now(UTC),
            max_leads=1,
            min_age_minutes=10,
            send=lambda lead_id, tenant_id, key: sent.append(lead_id),
        )
        session.commit()
    assert len(re_driven) == 1  # the bound bit: 2 stale leads, 1 re-driven
    assert len(sent) == 1  # the send callback fired exactly once


def test_stale_enriching_leads_are_re_driven(owner_engine, isolated_tenants) -> None:
    """E-2 amendment: a lead stuck in ``enriching`` past the threshold is a dead
    run (the process that could stamp it is gone) — the sweeper recovers it."""
    sent: list[UUID] = []
    factory = sessionmaker(bind=owner_engine, expire_on_commit=False)
    with factory() as session:
        session.execute(text("UPDATE leads SET status = 'enriching'"))
        session.commit()
        _age_all(session, hours=1.0)
        re_driven = sweep_stale_received(
            session,
            now=datetime.now(UTC),
            max_leads=25,
            min_age_minutes=10,
            send=lambda lead_id, tenant_id, key: sent.append(lead_id),
        )
        session.commit()
    assert len(re_driven) == 2  # enriching is swept like received
    assert len(sent) == 2


def test_fresh_enriching_leads_are_never_re_driven(
    owner_engine, isolated_tenants
) -> None:
    """E-2 amendment: a live run holds its lead in ``enriching`` for seconds —
    the age threshold protects it from the sweeper."""
    sent: list[UUID] = []
    factory = sessionmaker(bind=owner_engine, expire_on_commit=False)
    with factory() as session:
        session.execute(text("UPDATE leads SET status = 'enriching'"))
        session.commit()
        sweep_stale_received(
            session,
            now=datetime.now(UTC),
            max_leads=25,
            min_age_minutes=10,
            send=lambda lead_id, tenant_id, key: sent.append(lead_id),
        )
        session.commit()
    assert sent == []
