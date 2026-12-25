"""Phase 7: tenants.persona and the scoring_results attempt shape.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-25

Decision P7-4: intent scoring injects the tenant's buying persona into the
system prompt — a nullable TEXT column on tenants, with the product's default
persona as the fallback when NULL.

Decision P7-7 (E-2 applied to scoring): a dead scoring run must leave a
terminal stamp. scoring_results grows a nullable ``error`` column, and
``score``/``reasoning`` relax to nullable — successful rows keep them filled,
a stamp row carries the reason instead. ``flags`` stays NOT NULL and its
content is allowlisted in the application schema (P7-3 amended): no free-form
text from the model ever reaches routing.
"""

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column("tenants", sa.Column("persona", sa.Text(), nullable=True))
    op.add_column("scoring_results", sa.Column("error", sa.Text(), nullable=True))
    op.alter_column(
        "scoring_results", "score", existing_type=sa.Integer(), nullable=True
    )
    op.alter_column(
        "scoring_results", "reasoning", existing_type=sa.Text(), nullable=True
    )


def downgrade() -> None:
    op.alter_column(
        "scoring_results", "reasoning", existing_type=sa.Text(), nullable=False
    )
    op.alter_column(
        "scoring_results", "score", existing_type=sa.Integer(), nullable=False
    )
    op.drop_column("scoring_results", "error")
    op.drop_column("tenants", "persona")
