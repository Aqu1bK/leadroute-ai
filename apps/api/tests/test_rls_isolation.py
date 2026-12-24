"""Cross-tenant isolation through row-level security alone.

Every test here connects as ``leadroute_app`` — the application role, subject to RLS.
Running them as the table owner would prove nothing: the owner is exempt unless the
table is FORCEd, and a broken policy would go unnoticed (decision D-4, the owner's hard
requirement). The statements carry no ``tenant_id`` filter on purpose: the primary guard
(ADR-004's repository filter) does not exist yet, so what these tests prove is exactly
the backstop.
"""

import pytest
import sqlalchemy as sa
from app.db.models import Enrichment, Lead, Role, Tenant
from app.security.tenant_isolation import set_current_tenant
from sqlalchemy import select, update
from sqlalchemy.orm import Session


def test_current_tenant_shows_only_its_rows(
    app_session: Session, isolated_tenants
) -> None:
    """Bound to tenant A, the session sees A's lead — and nothing of tenant B."""
    set_current_tenant(app_session, isolated_tenants.tenant_a_id)
    leads = app_session.scalars(select(Lead)).all()
    assert [str(lead.id) for lead in leads] == [str(isolated_tenants.lead_a_id)]


def test_other_tenant_setting_shows_the_other_rows(
    app_session: Session, isolated_tenants
) -> None:
    """The same session, bound to tenant B, sees only B's lead."""
    set_current_tenant(app_session, isolated_tenants.tenant_b_id)
    leads = app_session.scalars(select(Lead)).all()
    assert [str(lead.id) for lead in leads] == [str(isolated_tenants.lead_b_id)]


def test_without_tenant_setting_nothing_is_visible(
    app_session: Session, isolated_tenants
) -> None:
    """Fail-closed (ADR-004): with the setting unset, the policy rejects every row."""
    assert app_session.scalars(select(Lead)).all() == []
    assert app_session.scalars(select(Tenant)).all() == []


def test_tenants_table_is_scoped_by_its_own_id(
    app_session: Session, isolated_tenants
) -> None:
    """Bound to tenant A, the tenants table itself shows only tenant A."""
    set_current_tenant(app_session, isolated_tenants.tenant_a_id)
    tenants = app_session.scalars(select(Tenant)).all()
    assert [str(tenant.id) for tenant in tenants] == [str(isolated_tenants.tenant_a_id)]


def test_insert_into_foreign_tenant_is_rejected(
    app_session: Session, isolated_tenants
) -> None:
    """Bound to tenant A, writing a row stamped with B's id violates the policy.

    The database answers with ``InsufficientPrivilege`` — "new row violates row-level
    security policy" — which SQLAlchemy wraps as ``ProgrammingError``.
    """
    set_current_tenant(app_session, isolated_tenants.tenant_a_id)
    forged = Lead(
        tenant_id=isolated_tenants.tenant_b_id,
        source="attack",
        payload={"claimed": "b"},
    )
    app_session.add(forged)
    with pytest.raises(sa.exc.ProgrammingError):
        app_session.flush()
    app_session.rollback()


def test_cross_tenant_update_changes_nothing(
    app_session: Session, isolated_tenants
) -> None:
    """Bound to tenant A, an unfiltered UPDATE cannot reach B's lead."""
    set_current_tenant(app_session, isolated_tenants.tenant_a_id)
    result = app_session.execute(
        update(Lead)
        .where(Lead.id == isolated_tenants.lead_b_id)
        .values(status="stolen")
    )
    assert result.rowcount == 0


def test_roles_table_is_readable_without_a_tenant(
    app_session: Session, isolated_tenants
) -> None:
    """The global role definitions have no policy: readable with no tenant bound."""
    names = {role.name for role in app_session.scalars(select(Role)).all()}
    assert {"owner", "admin", "member"} <= names


def test_dedup_key_rejects_duplicates_within_a_tenant(
    app_session: Session, isolated_tenants
) -> None:
    """The partial unique index makes intake idempotency a database guarantee."""
    set_current_tenant(app_session, isolated_tenants.tenant_a_id)
    duplicate = Lead(
        tenant_id=isolated_tenants.tenant_a_id,
        source="fixture",
        payload={"again": True},
        dedup_key="fixture-lead-a",
    )
    app_session.add(duplicate)
    with pytest.raises(sa.exc.IntegrityError):
        app_session.flush()
    app_session.rollback()


def test_tenant_setting_survives_commits(
    app_session: Session, isolated_tenants
) -> None:
    """The after_begin hook re-applies the binding on every new transaction: bind
    once, commit twice, and the next write still passes row-level security as the
    application role. This used to require a manual re-bind at each commit site —
    run_enrichment forgot one and silently violated RLS (2026-12-24)."""
    set_current_tenant(app_session, isolated_tenants.tenant_a_id)
    app_session.commit()
    app_session.commit()  # nothing pending; a fresh transaction either way
    stamp = Enrichment(
        tenant_id=isolated_tenants.tenant_a_id,
        lead_id=isolated_tenants.lead_a_id,
        provider="rls-hook-check",
        status="no_usable_data",
        data={"attempts": [{"status": "no_usable_data", "credits_spent": 0}]},
    )
    app_session.add(stamp)
    app_session.flush()  # WITH CHECK passes: the setting was re-applied
    app_session.rollback()  # the fixture's tenant delete cascades the row too


def test_cross_tenant_write_after_commits_is_still_rejected(
    app_session: Session, isolated_tenants
) -> None:
    """The hook re-applies tenant A after commits — it must not weaken the
    WITH CHECK: a row stamped with B's ids still violates the policy."""
    set_current_tenant(app_session, isolated_tenants.tenant_a_id)
    app_session.commit()
    forged = Enrichment(
        tenant_id=isolated_tenants.tenant_b_id,
        lead_id=isolated_tenants.lead_b_id,
        provider="rls-forged",
        status="no_usable_data",
    )
    app_session.add(forged)
    with pytest.raises(sa.exc.ProgrammingError):
        app_session.flush()
    app_session.rollback()
