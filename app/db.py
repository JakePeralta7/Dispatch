"""Async database engine/session plumbing and startup schema initialisation.

PostgreSQL 18 is the only database: Alembic exclusively owns the schema (there
is no ``create_all`` path in the application). Nothing here is an import-time
singleton -- :func:`create_engine` and :func:`create_session_factory` take an
explicit URL, the FastAPI lifespan owns the process-wide instances on
``app.state``, and :func:`init_db` receives the deployment URL as an argument
(it never reads the settings singleton itself).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi import FastAPI, Request
from sqlalchemy import MetaData, inspect, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from alembic import command

# Fallback DSN for transports that never run the FastAPI lifespan (tests,
# embedded apps), shared with ``app.config.Settings``: the single literal
# lives in :mod:`app.defaults`. Production always receives the deployment
# URL on ``app.state.settings``.
from app.defaults import DEFAULT_DATABASE_URL
from app.events import bind_event_bus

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
# (0, 0), the scheduler leadership lock uses (0, "SCHD") and task column moves
# key on (project_id, status_id) with serial project ids >= 1. Key 1 == 0 is
# reserved for non-row locks, so (0, "MIGR") cannot collide with any of them.
MIGRATION_LOCK_KEY_1 = 0
MIGRATION_LOCK_KEY_2 = 0x4D494752  # "MIGR"


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


# Explicit pool budget for every production engine (Ampy3 template; see
# README "Database connection budget" for the arithmetic against Postgres
# ``max_connections=200`` in compose.yaml). This module stays settings-free:
# callers pass numbers from ``app.config.Settings`` (see
# :func:`create_engine_from_settings`), and these defaults pin the same
# values for URL-only callers (tests, fallbacks). Per-process worst case is
# pool_size + max_overflow connections.
DEFAULT_POOL_SIZE = 10
DEFAULT_MAX_OVERFLOW = 5
DEFAULT_POOL_TIMEOUT_SECONDS = 30
DEFAULT_POOL_RECYCLE_SECONDS = 3600
DEFAULT_STATEMENT_TIMEOUT_MS = 60_000


def create_engine(
    database_url: str,
    *,
    pool_size: int = DEFAULT_POOL_SIZE,
    max_overflow: int = DEFAULT_MAX_OVERFLOW,
    pool_timeout: int = DEFAULT_POOL_TIMEOUT_SECONDS,
    pool_recycle: int = DEFAULT_POOL_RECYCLE_SECONDS,
    statement_timeout_ms: int = DEFAULT_STATEMENT_TIMEOUT_MS,
) -> AsyncEngine:
    """Create the async engine for *database_url* (no global state).

    Every pool knob is explicit (no SQLAlchemy defaults): a bounded pool with
    ``pool_pre_ping`` so dead connections are detected at checkout, finite
    ``pool_recycle`` so connections age out across a Postgres restart, and
    ``pool_timeout`` so borrowers fail fast instead of queueing unboundedly
    when Postgres is saturated.

    ``statement_timeout_ms`` is applied per connection as an asyncpg
    ``server_settings`` startup parameter (the Ampy3 pattern), bounding any
    single query server-side; ``0`` explicitly disables it (the parameter is
    always sent, so a server-global default cannot re-enable it).
    Long-lived or long-running
    roles must pass ``0``: the migration role (``init_db``'s temporary engine
    and the lifespan's migration engine) because DDL and the advisory-lock
    wait can legitimately exceed any query timeout, and any future
    LISTEN/NOTIFY connection, which must never be cancelled while idle.
    """
    # Always transmit the value, including "0": omitting it would inherit any
    # server-global statement_timeout (postgresql.conf / ALTER SYSTEM), which
    # could cancel long migration DDL or the advisory-lock wait despite the
    # caller passing 0.
    connect_args: dict[str, Any] = {
        "server_settings": {"statement_timeout": str(statement_timeout_ms)}
    }
    return create_async_engine(
        database_url,
        pool_size=pool_size,
        max_overflow=max_overflow,
        pool_timeout=pool_timeout,
        pool_recycle=pool_recycle,
        pool_pre_ping=True,
        connect_args=connect_args,
    )


def create_engine_from_settings(
    settings: Any,
    *,
    statement_timeout_ms: int | None = None,
) -> AsyncEngine:
    """Create the production engine from a ``Settings``-shaped object.

    Duck-typed (``getattr`` with the ``DEFAULT_*`` fallbacks) so this module
    never imports ``app.config``: the settings singleton stays with the
    composition layer, and test doubles lacking a pool field get the defaults.
    ``statement_timeout_ms`` overrides the settings value when given (the
    migration role passes ``0``); ``None`` keeps the settings value.
    """
    timeout_ms = (
        getattr(settings, "db_statement_timeout_ms", DEFAULT_STATEMENT_TIMEOUT_MS)
        if statement_timeout_ms is None
        else statement_timeout_ms
    )
    return create_engine(
        settings.database_url,
        pool_size=getattr(settings, "db_pool_size", DEFAULT_POOL_SIZE),
        max_overflow=getattr(settings, "db_max_overflow", DEFAULT_MAX_OVERFLOW),
        pool_timeout=getattr(settings, "db_pool_timeout_seconds", DEFAULT_POOL_TIMEOUT_SECONDS),
        pool_recycle=getattr(settings, "db_pool_recycle_seconds", DEFAULT_POOL_RECYCLE_SECONDS),
        statement_timeout_ms=timeout_ms,
    )


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Build the async session factory used by request handlers.

    ``expire_on_commit=False``: after a commit, async code cannot trigger the
    lazy reload an expired attribute would need, so callers keep the committed
    values instead of an implicit IO surprise.
    """
    return async_sessionmaker(engine, expire_on_commit=False)


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """FastAPI dependency yielding a session from the app's factory.

    The serving app's event bus is bound onto the session's info so the
    post-commit activity hook publishes through this app's bus only:
    two app instances in one process never cross-publish.
    """
    session_factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
    async with session_factory() as session:
        event_bus = getattr(request.app.state, "event_bus", None)
        if event_bus is not None:
            bind_event_bus(session.info, event_bus)
        yield session


def ensure_session_factory(app: FastAPI) -> async_sessionmaker[AsyncSession]:
    """Return *app*'s session factory, lazily building one when lifespan did not.

    The FastAPI lifespan owns the production engine/factory on ``app.state``.
    Transports that never run it (Starlette's TestClient, embedded apps) still
    need a pool: the first caller creates it from ``app.state.settings`` when
    present -- so the pool knobs apply -- otherwise from
    :data:`DEFAULT_DATABASE_URL`, and caches both engine and factory on
    ``app.state`` so every later user shares one pool created in the serving
    event loop. This module stays settings-free: the settings object is read
    duck-typed from ``app.state``, never imported.
    """
    factory: async_sessionmaker[AsyncSession] | None = getattr(app.state, "session_factory", None)
    if factory is not None:
        return factory
    settings = getattr(app.state, "settings", None)
    database_url = getattr(settings, "database_url", None) or DEFAULT_DATABASE_URL
    engine = (
        create_engine_from_settings(settings)
        if settings is not None and database_url == getattr(settings, "database_url", None)
        else create_engine(database_url)
    )
    app.state.engine = engine
    factory = create_session_factory(engine)
    app.state.session_factory = factory
    return factory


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
            # Unlock failures must never mask the upgrade outcome: log and
            # fall through so the original exception (if any) propagates
            # unchanged. Cancellation is never swallowed. A failed unlock
            # only leaks the session lock on this pooled connection until
            # it is recycled/closed, which the log line makes visible.
            try:
                await lock_conn.execute(
                    text("SELECT pg_advisory_unlock(:key1, :key2)"),
                    {"key1": MIGRATION_LOCK_KEY_1, "key2": MIGRATION_LOCK_KEY_2},
                )
                await lock_conn.commit()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("failed to release the startup migration advisory lock")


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
    created and disposed here. The temporary engine is the migration role:
    ``statement_timeout_ms=0``, so DDL and the advisory-lock wait are never
    cancelled mid-upgrade. When a caller shares its engine, that engine's
    settings apply as-is (the lifespan shares a dedicated migration engine
    for exactly this reason).
    """
    own_engine = engine is None
    active_engine = (
        engine if engine is not None else create_engine(database_url, statement_timeout_ms=0)
    )
    try:
        await _upgrade_with_recovery(active_engine, alembic_config(database_url, alembic_ini))
    finally:
        if own_engine:
            await active_engine.dispose()
