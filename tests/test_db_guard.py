"""The destructive-fixtures guard: refuse databases not marked as disposable.

The suite truncates every table and drops the public schema, so it must never
run against a database whose name does not advertise that (`*_test*`), unless
the operator explicitly opts in with ``DISPATCH_TEST_ALLOW_DESTRUCTIVE=1``.
These tests exercise the guard directly against scratch databases so narrowing
it cannot silently regress into data loss.
"""

from __future__ import annotations

import secrets

import pytest
from quoin_devtools.testing import quote_identifier
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import create_engine

_OVERRIDE_ENV = "DISPATCH_TEST_ALLOW_DESTRUCTIVE"


async def _execute_autocommit(engine: AsyncEngine, statement: str) -> None:
    """Run a statement that cannot be inside a transaction (CREATE/DROP DATABASE)."""
    async with engine.connect() as conn:
        autocommit = await conn.execution_options(isolation_level="AUTOCOMMIT")
        await autocommit.execute(text(statement))


def _scratch_url(database_url: str, database: str) -> str:
    return make_url(database_url).set(database=database).render_as_string(hide_password=False)


def _scratch_name(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(4)}"


async def _assert_guard_behaviour(
    database_url: str,
    destructive_database_guard,
    *,
    name: str,
    refused: bool,
) -> None:
    admin = create_engine(database_url)
    await _execute_autocommit(admin, f"CREATE DATABASE {quote_identifier(name)}")
    scratch = create_engine(_scratch_url(database_url, name))
    try:
        if refused:
            with pytest.raises(
                pytest.UsageError,
                match=rf"Refusing destructive test fixtures.*'{name}'.*_test.*"
                rf"{_OVERRIDE_ENV}",
            ):
                await destructive_database_guard(scratch)
        else:
            await destructive_database_guard(scratch)
    finally:
        await scratch.dispose()
        await _execute_autocommit(admin, f"DROP DATABASE {quote_identifier(name)} WITH (FORCE)")
        await admin.dispose()


async def test_guard_refuses_a_database_not_marked_as_test(
    database_url: str,
    destructive_database_guard,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(_OVERRIDE_ENV, raising=False)
    await _assert_guard_behaviour(
        database_url,
        destructive_database_guard,
        name=_scratch_name("dispatch_guard"),
        refused=True,
    )


async def test_guard_allows_a_test_named_database(
    database_url: str,
    destructive_database_guard,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(_OVERRIDE_ENV, raising=False)
    await _assert_guard_behaviour(
        database_url,
        destructive_database_guard,
        name=_scratch_name("dispatch_guard_test"),
        refused=False,
    )


async def test_guard_allows_the_explicit_override(
    database_url: str,
    destructive_database_guard,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(_OVERRIDE_ENV, "1")
    await _assert_guard_behaviour(
        database_url,
        destructive_database_guard,
        name=_scratch_name("dispatch_guard"),
        refused=False,
    )
