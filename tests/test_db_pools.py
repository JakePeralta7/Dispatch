"""Explicit pool budget: engine kwargs from Settings and the documented
arithmetic against Postgres ``max_connections`` (compose.yaml + docs/database.md).

Unit cases build engines that never connect (the URLs are inert); the live
case reads ``current_setting('statement_timeout')`` back from a real
Postgres connection per role. Pool internals have no public getters in
SQLAlchemy, so the assertions read them from ``vars(pool)``.
"""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.pool import QueuePool

from app.config import Settings
from app.db import (
    DEFAULT_MAX_OVERFLOW,
    DEFAULT_POOL_RECYCLE_SECONDS,
    DEFAULT_POOL_SIZE,
    DEFAULT_POOL_TIMEOUT_SECONDS,
    create_engine,
    create_engine_from_settings,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
# Never dialled: engine construction is lazy, so unit cases need no server.
UNUSED_URL = "postgresql+asyncpg://dispatch:dispatch@localhost:5432/dispatch_unused"


def _assert_pool(
    engine: AsyncEngine, *, size: int, overflow: int, timeout: int, recycle: int
) -> None:
    pool = cast(QueuePool, engine.pool)
    attrs = vars(pool)
    assert pool.size() == size
    assert attrs["_max_overflow"] == overflow
    assert attrs["_timeout"] == timeout
    assert attrs["_recycle"] == recycle
    assert attrs["_pre_ping"] is True


async def test_create_engine_defaults_are_explicit() -> None:
    engine = create_engine(UNUSED_URL)
    try:
        _assert_pool(
            engine,
            size=DEFAULT_POOL_SIZE,
            overflow=DEFAULT_MAX_OVERFLOW,
            timeout=DEFAULT_POOL_TIMEOUT_SECONDS,
            recycle=DEFAULT_POOL_RECYCLE_SECONDS,
        )
    finally:
        await engine.dispose()


async def test_engine_from_settings_honours_settings() -> None:
    settings = Settings(
        database_url=UNUSED_URL,
        db_pool_size=7,
        db_max_overflow=3,
        db_pool_timeout_seconds=9,
        db_pool_recycle_seconds=111,
        db_statement_timeout_ms=2222,
    )
    engine = create_engine_from_settings(settings)
    try:
        _assert_pool(engine, size=7, overflow=3, timeout=9, recycle=111)
    finally:
        await engine.dispose()


async def test_engine_from_settings_falls_back_to_defaults() -> None:
    # Duck-typed doubles without pool fields (lazy-fallback stubs) must get
    # exactly the pinned defaults.
    engine = create_engine_from_settings(SimpleNamespace(database_url=UNUSED_URL))
    try:
        _assert_pool(
            engine,
            size=DEFAULT_POOL_SIZE,
            overflow=DEFAULT_MAX_OVERFLOW,
            timeout=DEFAULT_POOL_TIMEOUT_SECONDS,
            recycle=DEFAULT_POOL_RECYCLE_SECONDS,
        )
    finally:
        await engine.dispose()


async def test_statement_timeout_zero_is_transmitted_explicitly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ms=0 must still send server_settings statement_timeout="0".

    Omitting the startup parameter would inherit any server-global
    statement_timeout (postgresql.conf / ALTER SYSTEM) and could cancel
    migration DDL or the advisory-lock wait despite the caller passing 0.
    The live ``current_setting`` check below cannot detect that omission
    when the server defaults to 0, so capture the creation kwargs instead.
    """
    import app.db as db_module

    captured: dict[str, Any] = {}
    real_create = db_module.create_async_engine

    def recording_create_async_engine(*args: Any, **kwargs: Any) -> AsyncEngine:
        captured.update(kwargs)
        return real_create(*args, **kwargs)

    monkeypatch.setattr(db_module, "create_async_engine", recording_create_async_engine)

    migration = db_module.create_engine(UNUSED_URL, statement_timeout_ms=0)
    try:
        assert captured["connect_args"] == {"server_settings": {"statement_timeout": "0"}}
    finally:
        await migration.dispose()

    captured.clear()
    via_settings = create_engine_from_settings(
        Settings(database_url=UNUSED_URL, db_statement_timeout_ms=1234),
        statement_timeout_ms=0,
    )
    try:
        assert captured["connect_args"] == {"server_settings": {"statement_timeout": "0"}}
    finally:
        await via_settings.dispose()

    captured.clear()
    default = db_module.create_engine(UNUSED_URL)
    try:
        assert captured["connect_args"] == {"server_settings": {"statement_timeout": "60000"}}
    finally:
        await default.dispose()


async def _statement_timeout_of(engine: AsyncEngine) -> str:
    async with engine.connect() as conn:
        return str(
            (await conn.execute(text("SELECT current_setting('statement_timeout')"))).scalar_one()
        )


async def test_statement_timeout_is_wired_per_role(database_url: str) -> None:
    web = create_engine_from_settings(
        Settings(database_url=database_url, db_statement_timeout_ms=1234)
    )
    migration = create_engine_from_settings(
        Settings(database_url=database_url, db_statement_timeout_ms=1234),
        statement_timeout_ms=0,
    )
    try:
        assert await _statement_timeout_of(web) == "1234ms"
        # Migration role: disabled (0), so DDL / lock waits are never cancelled.
        assert await _statement_timeout_of(migration) == "0"
    finally:
        await web.dispose()
        await migration.dispose()


def test_documented_budget_matches_code_and_compose() -> None:
    compose = (REPO_ROOT / "compose.yaml").read_text(encoding="utf-8")
    match = re.search(r"max_connections=(\d+)", compose)
    assert match is not None, "compose.yaml must set max_connections explicitly"
    max_connections = int(match.group(1))

    settings = Settings()
    per_process = settings.db_pool_size + settings.db_max_overflow
    assert per_process == DEFAULT_POOL_SIZE + DEFAULT_MAX_OVERFLOW

    database_doc = (REPO_ROOT / "docs" / "database.md").read_text(encoding="utf-8")
    assert str(max_connections) in database_doc
    for replicas in (1, 2, 4, 8):
        worst_case = replicas * per_process
        assert worst_case <= 0.7 * max_connections
        assert re.search(rf"\|\s*{worst_case}\s*\|", database_doc), (
            f"docs/database.md budget table is missing the {replicas}-process "
            f"worst case {worst_case}"
        )
