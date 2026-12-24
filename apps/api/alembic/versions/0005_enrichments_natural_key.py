"""Enrichments: the natural key (tenant_id, lead_id, provider).

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-24

Phase 7 entry blocker B1 (2026-12-24): LangGraph's fault-tolerance doc is explicit
that a retry re-runs the node from the start and does not make external side
effects happen exactly once — application code must make them idempotent. One
enrichment attempt per provider per lead is that idempotency: the unique index
makes the database the dedupe guarantee (the Phase 5 lesson again), and the
repository upserts on conflict instead of inserting a duplicate row when a retry
reaches the persistence step twice.
"""

from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_index(
        "uq_enrichments_tenant_lead_provider",
        "enrichments",
        ["tenant_id", "lead_id", "provider"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("uq_enrichments_tenant_lead_provider", table_name="enrichments")
