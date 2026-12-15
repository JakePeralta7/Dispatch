"""Async database engine/session plumbing and startup schema initialisation.

PostgreSQL 18 is the only database: Alembic exclusively owns the schema (there
is no ``create_all`` path in the application). Nothing here is an import-time
singleton -- :func:`create_engine` and :func:`create_session_factory` take an
explicit URL, the FastAPI lifespan owns the process-wide instances on
``app.state``, and :func:`init_db` receives the deployment URL as an argument
(it never reads the settings singleton itself).
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi import Request
from sqlalchemy import MetaData, inspect, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from alembic import command

logger = logging.getLogger("dispatch.db")

REPO_ROOT = Path(__file__).resolve().parents[1]
ALEMBIC_INI = REPO_ROOT / "alembic.ini"

# Deterministic constraint/index names: Alembic autogenerate and the
# hand-written migrations agree because both use this same convention (the
# migration operations inherit it from ``target_metadata``).
NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_name)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

# The ORM baseline revision. Restamping here and replaying every later revision
# is the recovery path for a database whose stamp no longer exists in
# ``alembic/versions/`` or that was never stamped at all.
BASELINE_REVISION = "0001"

# Session advisory-lock key pair serialising the startup migration sequence.
# Dispatch's other advisory locks use the two-integer namespace: setup claims
# (0, 0) and task column moves key on (project_id, status_id) with serial
# project ids >= 1. Key 1 == 0 is reserved for non-row locks, so
# (0, "MIGR") cannot collide with either lock.
MIGRATION_LOCK_KEY_1 = 0
MIGRATION_LOCK_KEY_2 = 0x4D494752  # "MIGR"


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


def create_engine(database_url: str) -> AsyncEngine:
    """Create the async engine for *database_url* (no global state)."""
    return create_async_engine(database_url)


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Build the async session factory used by request handlers.

    ``expire_on_commit=False``: after a commit, async code cannot trigger the
    lazy reload an expired attribute would need, so callers keep the committed
    values instead of an implicit IO surprise.
    """
    return async_sessionmaker(engine, expire_on_commit=False)


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """FastAPI dependency yielding a session from the app's factory."""
    session_factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
    async with session_factory() as session:
        yield session


def alembic_config(database_url: str, ini_path: Path | None = None) -> Config:
    """Alembic config pointed at this repo's migrations and *database_url*."""
    cfg = Config(str(ini_path or ALEMBIC_INI))
    cfg.set_main_option("script_location", str(REPO_ROOT / "alembic"))
    # configparser interpolates ``%``; a URL-encoded password may contain it.
    cfg.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    return cfg


async def _alembic_state(engine: AsyncEngine) -> tuple[bool, list[str]]:
    """Return ``(has_version_table, stamped_revisions)`` for the database."""

    def _read(sync_conn: Any) -> tuple[bool, list[str]]:
        inspector = inspect(sync_conn)
        if not inspector.has_table("alembic_version"):
            return False, []
        rows = sync_conn.execute(text("SELECT version_num FROM alembic_version")).fetchall()
        return True, [str(row[0]) for row in rows]

    async with engine.connect() as conn:
        return await conn.run_sync(_read)


async def _existing_app_tables(engine: AsyncEngine) -> list[str]:
    """Application tables (per the ORM metadata) already present."""
    import app.models  # noqa: F401  (register every table on Base.metadata)

    def _read(sync_conn: Any) -> list[str]:
        present = set(inspect(sync_conn).get_table_names())
        return sorted(name for name in Base.metadata.tables if name in present)

    async with engine.connect() as conn:
        return await conn.run_sync(_read)


def _known_revisions(cfg: Config) -> set[str]:
    """Every revision id present under ``alembic/versions/``."""
    script = ScriptDirectory.from_config(cfg)
    return {rev.revision for rev in script.walk_revisions()}


async def _restamp(engine: AsyncEngine, revision: str) -> None:
    """Rewrite ``alembic_version`` directly to *revision*.

    ``command.stamp`` cannot do this: Alembic resolves the *current* heads
    before stamping and raises ``ResolutionError`` for a deleted revision,
    which is exactly the state being recovered from. Delete + insert also
    discards stray duplicate rows.
    """
    async with engine.begin() as conn:
        await conn.execute(text("DELETE FROM alembic_version"))
        await conn.execute(
            text("INSERT INTO alembic_version (version_num) VALUES (:rev)"),
            {"rev": revision},
        )


async def _run_alembic(
    engine: AsyncEngine,
    cfg: Config,
    action: Callable[[Config, str], Any],
    revision: str,
) -> None:
    """Run a sync Alembic command against the async engine's connection.

    The migration environment honours ``config.attributes["connection"]`` (the
    mcp-gateway pattern), so no second engine or event loop is created and the
    command runs on this engine's driver.
    """

    def _run(sync_conn: Any) -> None:
        cfg.attributes["connection"] = sync_conn
        try:
            action(cfg, revision)
        finally:
            cfg.attributes.pop("connection", None)

    async with engine.connect() as conn:
        await conn.run_sync(_run)


async def _upgrade_with_recovery(engine: AsyncEngine, cfg: Config) -> None:
    """Upgrade to head, recovering unmanaged or stale-stamped databases.

    The entire check/restamp/upgrade sequence is serialised by a PostgreSQL
    session advisory lock so two concurrent starters cannot race the recovery
    or the migration itself. The lock lives on its own connection and is
    released on both success and failure.
    """
    async with engine.connect() as lock_conn:
        await lock_conn.execute(
            text("SELECT pg_advisory_lock(:key1, :key2)"),
            {"key1": MIGRATION_LOCK_KEY_1, "key2": MIGRATION_LOCK_KEY_2},
        )
        await lock_conn.commit()  # end the startup txn; the session lock persists
        try:
            await _upgrade_with_recovery_locked(engine, cfg)
        finally:
            await lock_conn.execute(
                text("SELECT pg_advisory_unlock(:key1, :key2)"),
                {"key1": MIGRATION_LOCK_KEY_1, "key2": MIGRATION_LOCK_KEY_2},
            )
            await lock_conn.commit()


async def _upgrade_with_recovery_locked(engine: AsyncEngine, cfg: Config) -> None:
    """Run the baseline-stamp recovery and upgrade while holding the lock.

    Two drifted states are recovered loudly instead of failing obscurely:

    * a stamp naming a revision deleted from ``alembic/versions/`` -- restamp
      to the ORM baseline, then upgrade to head;
    * application tables with no (or an empty) version stamp -- stamp the
      baseline, then upgrade, so migrations actually run instead of drift
      being masked by a head stamp.
    """
    _has_version_table, versions = await _alembic_state(engine)
    if versions:
        unknown = sorted(set(versions) - _known_revisions(cfg))
        if unknown:
            logger.error(
                "Database is stamped at unknown Alembic revision(s) %s (not present in "
                "alembic/versions/); restamping to %s and upgrading to head.",
                unknown,
                BASELINE_REVISION,
            )
            await _restamp(engine, BASELINE_REVISION)
        await _run_alembic(engine, cfg, command.upgrade, "head")
        return

    app_tables = await _existing_app_tables(engine)
    if app_tables:
        logger.error(
            "Database has application tables %s but no Alembic version stamp; "
            "stamping baseline %s and upgrading to head instead of silently "
            "stamping head. If this schema is already at head, stamp it at head "
            "manually after verifying it.",
            app_tables,
            BASELINE_REVISION,
        )
        await _run_alembic(engine, cfg, command.stamp, BASELINE_REVISION)
    await _run_alembic(engine, cfg, command.upgrade, "head")


async def init_db(
    database_url: str,
    *,
    engine: AsyncEngine | None = None,
    alembic_ini: Path | None = None,
) -> None:
    """Create or upgrade the schema for *database_url*.

    Alembic runs to head with baseline-stamp recovery. *engine* lets a caller
    (the FastAPI lifespan) share its pool; otherwise a temporary engine is
    created and disposed here.
    """
    own_engine = engine is None
    active_engine = engine if engine is not None else create_engine(database_url)
    try:
        await _upgrade_with_recovery(active_engine, alembic_config(database_url, alembic_ini))
    finally:
        if own_engine:
            await active_engine.dispose()
