"""Tenants: allow slug lookup so webhook authentication works under FORCE RLS.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-21

The inbound webhook names its tenant by slug in the path, and the tenant row must be
found *before* any tenant setting is bound — the same identity-before-tenant cycle the
users table hit (migration 0002), one layer earlier. The tenants policy gains one
disjunct: a row is also visible when its slug equals the transaction's
``app.current_tenant_slug`` setting, which the endpoint binds from the path before the
lookup. Authentication still happens after the lookup, in the signature check; the
uniform 401 does not reveal which slugs exist.
"""

from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | None = None
depends_on: str | None = None

TENANT_MATCH = "id = NULLIF(current_setting('app.current_tenant', true), '')::uuid"
SLUG_MATCH = "slug = NULLIF(current_setting('app.current_tenant_slug', true), '')"


def upgrade() -> None:
    op.execute("DROP POLICY tenant_isolation ON tenants")
    op.execute(
        f"CREATE POLICY tenant_isolation ON tenants "
        f"USING ({TENANT_MATCH} OR {SLUG_MATCH}) "
        f"WITH CHECK ({TENANT_MATCH} OR {SLUG_MATCH})"
    )


def downgrade() -> None:
    op.execute("DROP POLICY tenant_isolation ON tenants")
    op.execute(
        f"CREATE POLICY tenant_isolation ON tenants "
        f"USING ({TENANT_MATCH}) WITH CHECK ({TENANT_MATCH})"
    )
