"""Seed a demo tenant with users, roles and sample leads; idempotent (Phase 3).

Runs through the administrative connection (``owner_database_url``): it writes rows for
the demo tenant, and FORCE ROW LEVEL SECURITY (docs/adr/ADR-004) binds every role except
BYPASSRLS superusers — so the seed sets ``app.current_tenant`` per transaction, exactly
the mechanism the API itself will use. The global ``roles`` table has no policy.

Usage (the API package must be importable, so run through uv):

    cd apps/api
    uv run python ../../scripts/seed_demo.py

A second run finds every row already present and exits 0 without changing anything.
"""

import sys
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import Engine, create_engine, select
from sqlalchemy.orm import Session

# Make the API package importable: scripts/ sits one level below the repository root,
# apps/api one level below that.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps" / "api"))

from app.config import get_settings  # noqa: E402  (path set above, deliberately first)
from app.db.models import Lead, Role, RoleName, Tenant, User, UserRole  # noqa: E402
from app.security.tenant_isolation import set_current_tenant  # noqa: E402

ROLES: list[tuple[str, str]] = [
    (RoleName.OWNER.value, "Full control of one tenant, including its settings"),
    (RoleName.ADMIN.value, "Manages users, rules and configuration"),
    (RoleName.MEMBER.value, "Works with leads; cannot change tenant configuration"),
]

DEMO_TENANT_SLUG = "demo"

DEMO_USERS: list[tuple[str, str, RoleName]] = [
    ("alice@example.com", "Alice Owner", RoleName.OWNER),
    ("bob@example.com", "Bob Member", RoleName.MEMBER),
]

DEMO_LEADS: list[dict[str, object]] = [
    {
        "dedup_key": "demo-lead-1",
        "source": "demo-form",
        "contact_name": "Priya Sharma",
        "contact_email": "priya@acmerobotics.example",
        "company_name": "Acme Robotics",
        "company_size": 240,
        "payload": {
            "form": "contact-us",
            "message": "We need automated lead triage for our inbound demo requests.",
            "budget_usd": 4800,
        },
    },
    {
        "dedup_key": "demo-lead-2",
        "source": "demo-form",
        "contact_name": "TomasNovak",  # typos are real; intake cleans, not the seed
        "contact_email": "tomas@novaktrading.example",
        "company_name": "Novak Trading",
        "company_size": 18,
        "payload": {"form": "contact-us", "message": "Price list?"},
    },
    {
        "dedup_key": "demo-lead-3",
        "source": "partner-referral",
        "contact_name": "Lena Fischer",
        "contact_email": "lena@fischergmbh.example",
        "company_name": "Fischer GmbH",
        "company_size": 1200,
        "payload": {"referrer": "partner-portal", "urgency": "this-quarter"},
    },
]


def ensure_roles(session: Session) -> int:
    """Insert missing global role definitions. Returns how many were created."""
    created = 0
    for name, description in ROLES:
        exists = session.scalar(select(Role).where(Role.name == name))
        if exists is None:
            session.add(Role(name=name, description=description))
            created += 1
    return created


def seed_demo_tenant(session: Session) -> str:
    """Seed the demo tenant, its users and its leads; confirm if already present."""
    tenant = session.scalar(select(Tenant).where(Tenant.slug == DEMO_TENANT_SLUG))
    created_tenant = tenant is None
    if tenant is None:
        # The id is generated here: the RLS policy on `tenants` compares the row's id
        # with the transaction's app.current_tenant setting — the setting must name
        # the id before the row exists.
        tenant = Tenant(
            id=uuid4(),
            name="Demo Tenant",
            slug=DEMO_TENANT_SLUG,
            # Throwaway development secret (documented in .env.example); production
            # tenants set their own and never rely on a fallback (decision PM-1).
            webhook_hmac_secret="demo-webhook-secret",
            # The persona the scoring prompt injects (P7-4); NULL would fall back
            # to the product default in app/security/prompt_guards.py.
            persona=(
                "A mid-market B2B SaaS operations team (50-500 employees). They "
                "score on explicit product fit, a named company and role, and a "
                "work email; student addresses and consumer-only signups score low."
            ),
        )
    set_current_tenant(session, tenant.id)
    session.add(tenant)
    session.flush()
    tenant_id: UUID = tenant.id

    users_created = 0
    for email, display_name, role_name in DEMO_USERS:
        user = session.scalar(
            select(User).where(User.tenant_id == tenant_id, User.email == email)
        )
        if user is None:
            user = User(tenant_id=tenant_id, email=email, display_name=display_name)
            session.add(user)
            session.flush()
            users_created += 1
        role = session.scalar(select(Role).where(Role.name == role_name.value))
        if role is None:
            message = f"Role {role_name.value!r} missing; ensure_roles must run first"
            raise RuntimeError(message)
        binding = session.scalar(
            select(UserRole).where(
                UserRole.tenant_id == tenant_id,
                UserRole.user_id == user.id,
                UserRole.role_id == role.id,
            )
        )
        if binding is None:
            session.add(UserRole(tenant_id=tenant_id, user_id=user.id, role_id=role.id))

    leads_created = 0
    for spec in DEMO_LEADS:
        dedup_key = str(spec["dedup_key"])
        exists = session.scalar(
            select(Lead).where(Lead.tenant_id == tenant_id, Lead.dedup_key == dedup_key)
        )
        if exists is None:
            session.add(Lead(tenant_id=tenant_id, **spec))
            leads_created += 1

    session.commit()
    verb = "seeded" if created_tenant else "already present, verified"
    return (
        f"tenant '{DEMO_TENANT_SLUG}' {verb}; "
        f"users created {users_created}; leads created {leads_created}"
    )


def main() -> int:
    """Seed the demo data through the administrative connection."""
    settings = get_settings()
    engine: Engine = create_engine(settings.owner_database_url)
    try:
        with Session(engine) as session:
            roles_created = ensure_roles(session)
            session.commit()
            summary = seed_demo_tenant(session)
        print(f"roles created {roles_created}; {summary}")
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(main())
