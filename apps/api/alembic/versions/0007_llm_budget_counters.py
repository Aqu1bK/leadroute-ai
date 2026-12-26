"""Phase 7: the LLM daily budget counter, persisted.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-26

The free-tier budget guard kept its per-day request count in memory. That meant
every process restart granted a fresh day's allowance, and two workers each kept
their own count — on a 100/day quota, real overspend. The count now lives here,
one row per (provider, UTC day), claimed by a single atomic upsert so two
workers cannot both take the last request.

NOT tenant-scoped, deliberately: the quota belongs to OUR provider key and is
shared by every tenant. So the table carries no ``tenant_id`` and no row policy;
the application role gets an explicit grant, like ``roles``.
"""

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "llm_budget_counters",
        sa.Column("provider", sa.String(64), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("used", sa.Integer(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("provider", "day", name="pk_llm_budget_counters"),
    )
    op.execute("GRANT SELECT, INSERT, UPDATE ON llm_budget_counters TO leadroute_app")


def downgrade() -> None:
    op.drop_table("llm_budget_counters")
