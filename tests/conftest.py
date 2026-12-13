"""Shared fixtures: settings isolation, the app, and a real Postgres test DB.

PostgreSQL 18 is the only database, in production and in tests. The suite reads
``DISPATCH_TEST_DATABASE_URL``: ``tools/verify.py`` provisions a throwaway
``postgres:18-alpine`` container and exports it, CI supplies its service
container, and a developer may point it at any empty Postgres 18 database the
role owns (the migration tests reset its ``public`` schema). There is
deliberately no skip when the variable is missing -- the suite fails with
actionable instructions instead of silently passing on an untested setup.

The session fixture migrates the database once (``alembic upgrade head``,
including the startup baseline-stamp recovery); every test then starts from a
single ``TRUNCATE ... RESTART IDENTITY CASCADE``.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

import app.models as _models  # noqa: F401  (register every table on Base.metadata)
from app.config import Settings
from app.db import Base, create_engine, create_session_factory, get_session, init_db
from app.main import create_app

TEST_DATABASE_URL_ENV = "DISPATCH_TEST_DATABASE_URL"

_MISSING_URL_MESSAGE = (
    f"{TEST_DATABASE_URL_ENV} is not set. The test suite runs against real "
    "PostgreSQL 18: run `python tools/verify.py` (it provisions a throwaway "
    f"container), or point {TEST_DATABASE_URL_ENV} at an empty PostgreSQL 18 "
    "database, e.g. postgresql+asyncpg://dispatch:dispatch@127.0.0.1:5432/dispatch."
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
    "DISPATCH_ATTACHMENT_DIR",
    "ATTACHMENT_DIR",
    "DISPATCH_TRUSTED_PROXIES",
    "TRUSTED_PROXIES",
    "DISPATCH_COOKIE_SECURE",
    "COOKIE_SECURE",
    "DISPATCH_LOG_LEVEL",
    "LOG_LEVEL",
]

# One statement covers every foreign-key cycle: RESTART IDENTITY resets the
# sequences so a growing activity id never depends on test order.
_TRUNCATE_SQL = (
    "TRUNCATE "
    + ", ".join(f'"{table.name}"' for table in Base.metadata.sorted_tables)
    + " RESTART IDENTITY CASCADE"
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
            f"(got a non-postgres scheme); PostgreSQL 18 is the only supported database."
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
        await init_db(url, engine=engine)
    finally:
        await engine.dispose()
    yield url


@pytest.fixture
async def db_engine(database_url: str) -> AsyncIterator[AsyncEngine]:
    """A per-test engine over an empty (truncated) schema."""
    engine = create_engine(database_url)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(_TRUNCATE_SQL))
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
async def empty_database(db_engine: AsyncEngine) -> AsyncEngine:
    """A blank ``public`` schema, for tests that build the schema themselves."""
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
