"""Users: allow self-lookup so identity resolution works under FORCE RLS.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-21

The API resolves the caller's identity before it knows the caller's tenant: the
subject from the verified token is matched against ``users.better_auth_id``. Under
FORCE row-level security (docs/adr/ADR-004) an unbound session saw zero users, so
every authenticated request failed with 401 — observed against the local container
and inherent to the design, not a Supabase quirk. This revision widens the users
policy by one disjunct: a row is also visible when its ``better_auth_id`` equals the
transaction's ``app.current_better_auth_id`` setting. A caller can only ever see its
own row through that path; every other row stays tenant-scoped.
"""

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | None = None
depends_on: str | None = None

TENANT_MATCH = (
    "tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid"
)
SELF_MATCH = (
    "better_auth_id = NULLIF(current_setting('app.current_better_auth_id', true), '')"
)


def upgrade() -> None:
    """Replace the users policy with tenant-or-self visibility."""
    op.execute("DROP POLICY tenant_isolation ON users")
    op.execute(
        f"CREATE POLICY tenant_isolation ON users "
        f"USING ({TENANT_MATCH} OR {SELF_MATCH}) "
        f"WITH CHECK ({TENANT_MATCH} OR {SELF_MATCH})"
    )


def downgrade() -> None:
    """Restore the original tenant-only policy."""
    op.execute("DROP POLICY tenant_isolation ON users")
    op.execute(
        f"CREATE POLICY tenant_isolation ON users "
        f"USING ({TENANT_MATCH}) WITH CHECK ({TENANT_MATCH})"
    )
