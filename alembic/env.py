"""Alembic environment: async engine, ORM metadata, deployment URL (Postgres).

Works three ways: the app (`app.db.init_db`) injects an open SQLAlchemy
connection via ``config.attributes["connection"]``; a bare ``alembic`` CLI run
builds an async engine from the configured URL; offline mode renders SQL.
"""

from __future__ import annotations

import asyncio
import sys
from logging.config import fileConfig
from pathlib import Path

from sqlalchemy import pool
from sqlalchemy.ext.asyncio import async_engine_from_config

from alembic import context

# Make the ``app`` package importable no matter which cwd runs the CLI.
_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

import app.models  # noqa: E402,F401  (register every table on Base.metadata)
from app.db import Base  # noqa: E402

config = context.config

# The app injects an already-open connection and has its own logging config;
# don't let alembic.ini's logging config clobber it.
_injected_connection = config.attributes.get("connection")

if config.config_file_name is not None and _injected_connection is None:
    fileConfig(config.config_file_name)


def _database_url() -> str:
    """Configured URL, else the deployment settings' URL for CLI use."""
    configured = config.get_main_option("sqlalchemy.url")
    if configured:
        return configured
    from app.config import Settings

    return Settings().database_url


# configparser interpolates ``%``; keep an escaped copy in the config while
# handing the true URL to the engine below.
config.set_main_option("sqlalchemy.url", _database_url().replace("%", "%%"))

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection) -> None:
    # PostgreSQL only: migrations render plain DDL with transactional ALTERs.
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    # Migration role (bare ``alembic`` CLI): NullPool (one connection, no
    # pooling) and statement_timeout explicitly "0" (always transmitted, so
    # a server-global default cannot cancel long-running DDL). The
    # app-injected path above instead runs on the caller's migration-role
    # engine (see ``app.db.init_db``).
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
        connect_args={"server_settings": {"statement_timeout": "0"}},
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


if _injected_connection is not None:
    do_run_migrations(_injected_connection)
elif context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
