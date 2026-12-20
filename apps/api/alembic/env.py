"""Alembic environment: synchronous, driven by the application settings.

Migrations connect through ``owner_database_url`` (decision D-4, 2026-12-20): creating
tables, roles and policies wants an administrative role, while the application itself
connects as the RLS-bound ``leadroute_app``. No URL lives in alembic.ini — this module
sets ``sqlalchemy.url`` from the settings at runtime.
"""

from logging.config import fileConfig

from alembic import context
from app.config import get_settings
from app.db.models import Base
from sqlalchemy import engine_from_config, pool

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """Emit SQL to standard output without connecting."""
    context.configure(
        url=get_settings().owner_database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Connect as the administrative role and run the migrations."""
    config.set_main_option("sqlalchemy.url", get_settings().owner_database_url)
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()
    connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
