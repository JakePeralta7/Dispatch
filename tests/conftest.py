"""Shared fixtures: settings isolation, the app, and a real Postgres test DB.

PostgreSQL 19 is the only database, in production and in tests. The suite reads
``DISPATCH_TEST_DATABASE_URL``: ``tools/verify.py`` provisions a throwaway
``postgres:19-alpine`` container and exports it, CI supplies its service
container, and a developer may point it at an empty Postgres 19 database.

Because the fixtures truncate every table and the migration tests drop the
``public`` schema, the guard (:func:`ensure_destructive_database`) refuses any
database whose name does not contain ``_test`` unless
``DISPATCH_TEST_ALLOW_DESTRUCTIVE=1`` is set; the throwaway container and CI
use ``dispatch_test``. There is deliberately no skip when the URL is missing --
the suite fails with actionable instructions instead of silently passing on an
untested setup.

The session fixture migrates the database once (``alembic upgrade head``,
including the startup baseline-stamp recovery); every test then starts from a
single ``TRUNCATE ... RESTART IDENTITY CASCADE``.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

import app.models as _models  # noqa: F401  (register every table on Base.metadata)
from app.api.deps import CurrentUser, get_current_user
from app.config import Settings
from app.db import Base, create_engine, create_session_factory, get_session, init_db
from app.events import bind_event_bus
from app.main import create_app
from app.models import SetupState, User, utcnow

TEST_DATABASE_URL_ENV = "DISPATCH_TEST_DATABASE_URL"

_MISSING_URL_MESSAGE = (
    f"{TEST_DATABASE_URL_ENV} is not set. The test suite runs against real "
    "PostgreSQL 19: run `python tools/verify.py` (it provisions a throwaway "
    f"container), or point {TEST_DATABASE_URL_ENV} at an empty PostgreSQL 19 "
    "database named like `dispatch_test` (the name must contain `_test`), e.g. "
    "postgresql+asyncpg://dispatch:dispatch@127.0.0.1:5432/dispatch_test."
)

# Every env var Settings understands (both spellings). Tests start from a
# clean environment and an empty cwd (so a developer's local `.env` next to
# the repo cannot leak in); individual tests set what they need.
_SETTINGS_ENV_KEYS = [
    "DISPATCH_BIND_HOST",
    "BIND_HOST",
    "DISPATCH_BIND_PORT",
    "BIND_PORT",
    "DATABASE_URL",
    "DISPATCH_DATABASE_URL",
    "DISPATCH_DB_POOL_SIZE",
    "DB_POOL_SIZE",
    "DISPATCH_DB_MAX_OVERFLOW",
    "DB_MAX_OVERFLOW",
    "DISPATCH_DB_POOL_TIMEOUT_SECONDS",
    "DB_POOL_TIMEOUT_SECONDS",
    "DISPATCH_DB_POOL_RECYCLE_SECONDS",
    "DB_POOL_RECYCLE_SECONDS",
    "DISPATCH_DB_STATEMENT_TIMEOUT_MS",
    "DB_STATEMENT_TIMEOUT_MS",
    "DISPATCH_ATTACHMENT_DIR",
    "ATTACHMENT_DIR",
    "DISPATCH_ATTACHMENT_MAX_BYTES",
    "ATTACHMENT_MAX_BYTES",
    "DISPATCH_CUSTOM_FIELDS_PER_PROJECT_LIMIT",
    "CUSTOM_FIELDS_PER_PROJECT_LIMIT",
    "DISPATCH_STORAGE_BACKEND",
    "STORAGE_BACKEND",
    "DISPATCH_EVENT_BUS",
    "EVENT_BUS",
    "DISPATCH_SETTINGS_KEY",
    "SETTINGS_KEY",
    "DISPATCH_TRUSTED_PROXIES",
    "TRUSTED_PROXIES",
    "DISPATCH_COOKIE_SECURE",
    "COOKIE_SECURE",
    "DISPATCH_OIDC_ENABLED",
    "OIDC_ENABLED",
    "DISPATCH_OIDC_ISSUER_URL",
    "OIDC_ISSUER_URL",
    "DISPATCH_OIDC_CLIENT_ID",
    "OIDC_CLIENT_ID",
    "DISPATCH_OIDC_CLIENT_SECRET",
    "OIDC_CLIENT_SECRET",
    "DISPATCH_OIDC_REDIRECT_URI",
    "OIDC_REDIRECT_URI",
    "DISPATCH_LOG_LEVEL",
    "LOG_LEVEL",
    "DISPATCH_ENABLE_DOCS",
    "ENABLE_DOCS",
    "DISPATCH_RETENTION_ENABLED",
    "RETENTION_ENABLED",
    "DISPATCH_RETENTION_ACTIVITY_DAYS",
    "RETENTION_ACTIVITY_DAYS",
    "DISPATCH_RETENTION_INTERVAL_SECONDS",
    "RETENTION_INTERVAL_SECONDS",
    "DISPATCH_RETENTION_BATCH_SIZE",
    "RETENTION_BATCH_SIZE",
    "DISPATCH_RETENTION_MAX_PER_RUN",
    "RETENTION_MAX_PER_RUN",
    "DISPATCH_SCHEDULER_ENABLED",
    "SCHEDULER_ENABLED",
    "DISPATCH_SCHEDULER_INTERVAL_SECONDS",
    "SCHEDULER_INTERVAL_SECONDS",
    "DISPATCH_SCHEDULER_BATCH_SIZE",
    "SCHEDULER_BATCH_SIZE",
    "DISPATCH_SCHEDULER_MAX_ATTEMPTS",
    "SCHEDULER_MAX_ATTEMPTS",
    "DISPATCH_REMINDER_DUE_SOON_MINUTES",
    "REMINDER_DUE_SOON_MINUTES",
    "DISPATCH_REMINDER_OVERDUE_ENABLED",
    "REMINDER_OVERDUE_ENABLED",
    "DISPATCH_REMINDER_TIMEZONE",
    "REMINDER_TIMEZONE",
    "DISPATCH_RETENTION_WEBHOOK_DELIVERY_DAYS",
    "RETENTION_WEBHOOK_DELIVERY_DAYS",
    "DISPATCH_RETENTION_WEBHOOK_DELIVERY_MAX_PER_SUBSCRIPTION",
    "RETENTION_WEBHOOK_DELIVERY_MAX_PER_SUBSCRIPTION",
    "DISPATCH_MFA_ENFORCEMENT",
    "MFA_ENFORCEMENT",
    "DISPATCH_MFA_GRACE_DAYS",
    "MFA_GRACE_DAYS",
    "DISPATCH_MFA_ISSUER",
    "MFA_ISSUER",
    "DISPATCH_SECURITY_RETENTION_DAYS",
    "SECURITY_RETENTION_DAYS",
    "DISPATCH_SECURITY_EXPORT_MAX_ROWS",
    "SECURITY_EXPORT_MAX_ROWS",
    "DISPATCH_WEBHOOKS_ENABLED",
    "WEBHOOKS_ENABLED",
    "DISPATCH_WEBHOOK_DISPATCH_INTERVAL_SECONDS",
    "WEBHOOK_DISPATCH_INTERVAL_SECONDS",
    "DISPATCH_WEBHOOK_TIMEOUT_SECONDS",
    "WEBHOOK_TIMEOUT_SECONDS",
    "DISPATCH_WEBHOOK_MAX_ATTEMPTS",
    "WEBHOOK_MAX_ATTEMPTS",
    "DISPATCH_WEBHOOK_RETRY_BASE_SECONDS",
    "WEBHOOK_RETRY_BASE_SECONDS",
    "DISPATCH_WEBHOOK_RETRY_MAX_SECONDS",
    "WEBHOOK_RETRY_MAX_SECONDS",
    "DISPATCH_WEBHOOK_ALLOW_PRIVATE_TARGETS",
    "WEBHOOK_ALLOW_PRIVATE_TARGETS",
    "DISPATCH_WEBHOOK_ALLOWED_HOSTS",
    "WEBHOOK_ALLOWED_HOSTS",
    "DISPATCH_EMAIL_ENABLED",
    "EMAIL_ENABLED",
    "DISPATCH_SMTP_HOST",
    "SMTP_HOST",
    "DISPATCH_SMTP_PORT",
    "SMTP_PORT",
    "DISPATCH_SMTP_SECURITY",
    "SMTP_SECURITY",
    "DISPATCH_SMTP_USERNAME",
    "SMTP_USERNAME",
    "DISPATCH_SMTP_PASSWORD",
    "SMTP_PASSWORD",
    "DISPATCH_SMTP_FROM_ADDRESS",
    "SMTP_FROM_ADDRESS",
    "DISPATCH_SMTP_FROM_NAME",
    "SMTP_FROM_NAME",
    "DISPATCH_SMTP_TIMEOUT_SECONDS",
    "SMTP_TIMEOUT_SECONDS",
    "DISPATCH_PUBLIC_BASE_URL",
    "PUBLIC_BASE_URL",
    "DISPATCH_WEB_PUSH_ENABLED",
    "WEB_PUSH_ENABLED",
    "DISPATCH_WEB_PUSH_VAPID_PUBLIC_KEY",
    "WEB_PUSH_VAPID_PUBLIC_KEY",
    "DISPATCH_WEB_PUSH_VAPID_PRIVATE_KEY",
    "WEB_PUSH_VAPID_PRIVATE_KEY",
    "DISPATCH_WEB_PUSH_SUBJECT",
    "WEB_PUSH_SUBJECT",
    "DISPATCH_WEB_PUSH_TTL_SECONDS",
    "WEB_PUSH_TTL_SECONDS",
    "DISPATCH_WEB_PUSH_TIMEOUT_SECONDS",
    "WEB_PUSH_TIMEOUT_SECONDS",
]

# One statement covers every foreign-key cycle: RESTART IDENTITY resets the
# sequences so a growing activity id never depends on test order.
_TRUNCATE_SQL = (
    "TRUNCATE "
    + ", ".join(f'"{table.name}"' for table in Base.metadata.sorted_tables)
    + " RESTART IDENTITY CASCADE"
)

# Test fixtures truncate every table and the migration tests drop the public
# schema, so the target database must be obviously disposable. The marker is
# part of the name (`dispatch_test`, `dispatch_test_ci`, ...); the escape hatch
# acknowledges the data loss explicitly instead of guessing.
DESTRUCTIVE_OVERRIDE_ENV = "DISPATCH_TEST_ALLOW_DESTRUCTIVE"
_TEST_DATABASE_MARKER = "_test"

DestructiveDatabaseGuard = Callable[[AsyncEngine], Awaitable[None]]


def _destructive_database_allowed(name: str) -> bool:
    if os.environ.get(DESTRUCTIVE_OVERRIDE_ENV, "").strip() == "1":
        return True
    return _TEST_DATABASE_MARKER in name


async def ensure_destructive_database(engine: AsyncEngine) -> None:
    """Refuse to run destructive fixtures against a non-disposable database.

    Runs before the first truncation, before the session migration, and before
    the schema drop, so pointing ``DISPATCH_TEST_DATABASE_URL`` at a real
    database fails read-only with instructions instead of deleting its rows.
    """
    async with engine.connect() as conn:
        name = str((await conn.execute(text("SELECT current_database()"))).scalar_one())
    if not _destructive_database_allowed(name):
        raise pytest.UsageError(
            f"Refusing destructive test fixtures against database {name!r}: the suite "
            "truncates every table and the migration tests drop the public schema. "
            f"Use a database whose name contains {_TEST_DATABASE_MARKER!r} (for example "
            f"dispatch_test), or set {DESTRUCTIVE_OVERRIDE_ENV}=1 to acknowledge that "
            "the database will be destroyed."
        )


def _test_database_url() -> str:
    """The configured test database URL, normalised to the asyncpg driver."""
    raw = os.environ.get(TEST_DATABASE_URL_ENV, "").strip()
    if not raw:
        raise pytest.UsageError(_MISSING_URL_MESSAGE)
    for prefix in ("postgresql://", "postgres://"):
        if raw.startswith(prefix):
            return raw.replace(prefix, "postgresql+asyncpg://", 1)
    if not raw.startswith("postgresql+asyncpg://"):
        raise pytest.UsageError(
            f"{TEST_DATABASE_URL_ENV} must be a PostgreSQL URL "
            f"(got a non-postgres scheme); PostgreSQL 19 is the only supported database."
        )
    return raw


@pytest.fixture(autouse=True)
def _clean_settings_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for key in _SETTINGS_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.chdir(tmp_path)


@pytest.fixture
def app() -> FastAPI:
    """A fresh app instance pointed at the test database."""
    return create_app(Settings(database_url=_test_database_url()))


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    """An async HTTP client against a fresh app.

    ``ASGITransport`` does not run lifespan, so no database connection is made
    unless a test opts in via a DB fixture.
    """
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac


@pytest.fixture(scope="session")
async def database_url() -> AsyncIterator[str]:
    """The test database, migrated to head exactly once per session."""
    url = _test_database_url()
    engine = create_engine(url)
    try:
        # Before the session migration touches the schema at all.
        await ensure_destructive_database(engine)
        await init_db(url, engine=engine)
    finally:
        await engine.dispose()
    yield url


@pytest.fixture
def destructive_database_guard() -> DestructiveDatabaseGuard:
    """The destructive-fixtures guard, exposed so tests can exercise it."""
    return ensure_destructive_database


@pytest.fixture
async def db_engine(database_url: str) -> AsyncIterator[AsyncEngine]:
    """A per-test engine over an empty (truncated) schema."""
    engine = create_engine(database_url)
    try:
        await ensure_destructive_database(engine)
        async with engine.begin() as conn:
            await conn.execute(text(_TRUNCATE_SQL))
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
async def empty_database(db_engine: AsyncEngine) -> AsyncEngine:
    """A blank ``public`` schema, for tests that build the schema themselves."""
    await ensure_destructive_database(db_engine)
    async with db_engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
    return db_engine


@pytest.fixture
def session_factory(db_engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Session factory bound to the test engine; later tasks reuse this."""
    return create_session_factory(db_engine)


@pytest.fixture
async def db_session(
    session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    """A session for direct model/query tests, rolled back on teardown."""
    async with session_factory() as session:
        yield session
        await session.rollback()


@pytest.fixture
def override_get_session(
    app: FastAPI, session_factory: async_sessionmaker[AsyncSession]
) -> Iterator[None]:
    """Point the app's ``get_session`` dependency at the test database."""

    async def _override() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = _override
    yield
    app.dependency_overrides.clear()


#: ``async with authed_client(user) as client:`` -- the stable helper Tasks 5/6
#: reuse. It installs both the database session and the ``get_current_user``
#: overrides for the duration of the block, then restores whatever was there.
AuthedClient = Callable[[User], AbstractAsyncContextManager[httpx.AsyncClient]]


@pytest.fixture
def authed_client(app: FastAPI, session_factory: async_sessionmaker[AsyncSession]) -> AuthedClient:
    """Factory for an HTTP client authenticated as *user* (DB test database)."""

    @asynccontextmanager
    async def _client(user: User) -> AsyncIterator[httpx.AsyncClient]:
        async def _current_user() -> CurrentUser:
            return CurrentUser(user=user)

        async def _session() -> AsyncIterator[AsyncSession]:
            async with session_factory() as session:
                # Same request-scoped injection the real get_session applies,
                # so activity publishes through this app's bus, not a global.
                bind_event_bus(session.info, app.state.event_bus)
                yield session

        # The override seam bypasses session auth, but the fail-closed and
        # CSRF middleware still run: a seeded user implies an instance that
        # already completed setup, so stamp the marker and prime an
        # (anonymous-bound) CSRF cookie the request hook echoes as a header.
        async with session_factory() as seed:
            state = await seed.get(SetupState, 1)
            if state is None:
                seed.add(SetupState(id=1, completed_at=utcnow()))
            elif state.completed_at is None:
                state.completed_at = utcnow()
            await seed.commit()

        holder: dict[str, httpx.AsyncClient] = {}

        async def _add_csrf_header(request: httpx.Request) -> None:
            if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
                token = holder["client"].cookies.get("dispatch_csrf")
                if token and "x-csrf-token" not in request.headers:
                    request.headers["X-CSRF-Token"] = token

        previous_user = app.dependency_overrides.get(get_current_user)
        previous_session = app.dependency_overrides.get(get_session)
        app.dependency_overrides[get_current_user] = _current_user
        app.dependency_overrides[get_session] = _session
        transport = httpx.ASGITransport(app=app)
        try:
            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://testserver",
                event_hooks={"request": [_add_csrf_header]},
            ) as http_client:
                holder["client"] = http_client
                await http_client.get("/api/v1/auth/csrf")
                yield http_client
        finally:
            _restore_override(app, get_current_user, previous_user)
            _restore_override(app, get_session, previous_session)

    return _client


def _restore_override(
    app: FastAPI, dependency: Callable[..., object], previous: Callable[..., object] | None
) -> None:
    if previous is None:
        app.dependency_overrides.pop(dependency, None)
    else:
        app.dependency_overrides[dependency] = previous
