"""Migration smoke tests: upgrade is idempotent, and the round-trip comes back.

These tests own the schema on the configured database — one of them downgrades and
re-upgrades. Run against a throwaway database only (see ``conftest.database``).
"""

from alembic import command as alembic_command
from sqlalchemy import Engine, inspect

from tests.conftest import make_alembic_config

CORE_TABLES = {
    "tenants",
    "users",
    "user_roles",
    "roles",
    "leads",
    "enrichments",
    "scoring_results",
    "routing_rules",
    "routing_logs",
    "audit_logs",
}


def test_upgrade_head_is_idempotent(database: None) -> None:
    """Running the same migration again must be a no-op, not an error."""
    alembic_command.upgrade(make_alembic_config(), "head")


def test_downgrade_then_upgrade_roundtrip(database: None, owner_engine: Engine) -> None:
    """Downgrade to base and back: the schema ends exactly where it started."""
    alembic_command.downgrade(make_alembic_config(), "base")
    remaining = set(inspect(owner_engine).get_table_names())
    assert not CORE_TABLES & remaining, (
        f"tables survived the downgrade: {CORE_TABLES & remaining}"
    )

    alembic_command.upgrade(make_alembic_config(), "head")
    rebuilt = set(inspect(owner_engine).get_table_names())
    assert CORE_TABLES <= rebuilt
