"""Tenants: per-tenant webhook HMAC secret.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-21

Decision PM-1: external form services cannot carry user tokens, so the inbound
webhook identifies its tenant by slug in the path and authenticates with an HMAC
key unique to that tenant. A NULL secret means unsigned webhooks are accepted in
the local environment only (FR-1's "optional HMAC"); production requires the
secret (tied to assumption A24's production guard).
"""

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column(
        "tenants",
        sa.Column("webhook_hmac_secret", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("tenants", "webhook_hmac_secret")
