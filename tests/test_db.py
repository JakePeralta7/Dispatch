from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncGenerator, Callable
from types import SimpleNamespace
from typing import Any, cast

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi import Request
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession, async_sessionmaker

import app.db as db_module
from alembic import command
from app.db import (
    BASELINE_REVISION,
    MIGRATION_LOCK_KEY_1,
    MIGRATION_LOCK_KEY_2,
    Base,
    alembic_config,
    create_engine,
    get_session,
    init_db,
)
from app.models import Session, User, utcnow


def _head_revision(database_url: str) -> str:
    head = ScriptDirectory.from_config(alembic_config(database_url)).get_current_head()
    assert head is not None
    return head


async def _upgrade_to_revision(engine: AsyncEngine, database_url: str, revision: str) -> None:
    cfg: Config = alembic_config(database_url)
    async with engine.connect() as conn:

        def _run(sync_conn) -> None:  # noqa: ANN001
            cfg.attributes["connection"] = sync_conn
            try:
                command.upgrade(cfg, revision)
            finally:
                cfg.attributes.pop("connection", None)

        await conn.run_sync(_run)


async def _table_names(engine: AsyncEngine) -> set[str]:
    async with engine.connect() as conn:
        return await conn.run_sync(lambda sync_conn: set(inspect(sync_conn).get_table_names()))


async def _restore_empty_database(database_url: str) -> None:
    """Rebuild the scratch schema and migrate it back to head.

    A failed concurrent-startup test can leave the shared database between
    revisions (an interrupted upgrade, or a CONCURRENTLY build that committed
    earlier DDL), which poisons every later test's TRUNCATE. This test owns an
    empty database, so dropping and re-migrating it is safe.
    """
    engine = create_engine(database_url)
    try:
        async with engine.begin() as conn:
            await conn.execute(text("DROP SCHEMA public CASCADE"))
            await conn.execute(text("CREATE SCHEMA public"))
        await init_db(database_url, engine=engine)
    finally:
        await engine.dispose()


async def _stamped_revisions(engine: AsyncEngine) -> list[str]:
    async with engine.connect() as conn:

        def _read(sync_conn) -> list[str]:  # noqa: ANN001
            if not inspect(sync_conn).has_table("alembic_version"):
                return []
            rows = sync_conn.execute(text("SELECT version_num FROM alembic_version")).fetchall()
            return [str(row[0]) for row in rows]

        return await conn.run_sync(_read)


async def _insert_user(engine: AsyncEngine, username: str) -> None:
    async with engine.begin() as conn:
        await conn.execute(
            text(
                'INSERT INTO "user" (username, display_name, password_hash) '
                "VALUES (:username, :display_name, 'hash')"
            ),
            {"username": username, "display_name": username.title()},
        )


async def _usernames(engine: AsyncEngine) -> list[str]:
    async with engine.connect() as conn:
        rows = await conn.execute(text('SELECT username FROM "user" ORDER BY id'))
        return [str(row[0]) for row in rows]


async def test_init_db_migrates_an_empty_database(
    empty_database: AsyncEngine, database_url: str
) -> None:
    assert await _table_names(empty_database) == set()

    await init_db(database_url, engine=empty_database)

    assert await _stamped_revisions(empty_database) == [_head_revision(database_url)]
    assert await _table_names(empty_database) == set(Base.metadata.tables) | {"alembic_version"}


async def test_init_db_is_idempotent(empty_database: AsyncEngine, database_url: str) -> None:
    await init_db(database_url, engine=empty_database)
    await init_db(database_url, engine=empty_database)

    assert await _stamped_revisions(empty_database) == [_head_revision(database_url)]
    assert await _table_names(empty_database) == set(Base.metadata.tables) | {"alembic_version"}


async def test_recovery_stamps_baseline_when_tables_exist_without_version_table(
    empty_database: AsyncEngine, database_url: str
) -> None:
    # Build the schema at the baseline revision only: recovery stamps the
    # baseline and then upgrades, so later revisions must still be pending.
    await _upgrade_to_revision(empty_database, database_url, BASELINE_REVISION)
    await _insert_user(empty_database, "survivor")
    async with empty_database.begin() as conn:
        await conn.execute(text("DROP TABLE alembic_version"))
    assert await _stamped_revisions(empty_database) == []

    await init_db(database_url, engine=empty_database)

    assert await _stamped_revisions(empty_database) == [_head_revision(database_url)]
    assert await _usernames(empty_database) == ["survivor"]


async def test_recovery_restamps_revision_deleted_from_migrations(
    empty_database: AsyncEngine, database_url: str
) -> None:
    await _upgrade_to_revision(empty_database, database_url, BASELINE_REVISION)
    await _insert_user(empty_database, "survivor")
    async with empty_database.begin() as conn:
        await conn.execute(text("UPDATE alembic_version SET version_num = '0000_deleted'"))
    assert await _stamped_revisions(empty_database) == ["0000_deleted"]

    await init_db(database_url, engine=empty_database)

    assert await _stamped_revisions(empty_database) == [_head_revision(database_url)]
    assert await _usernames(empty_database) == ["survivor"]


async def test_session_factory_round_trip(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        session.add(User(username="round-trip", display_name="Round Trip", password_hash="h"))
        await session.commit()
    async with session_factory() as session:
        users = (await session.execute(select(User))).scalars().all()
        assert [user.username for user in users] == ["round-trip"]


async def test_get_session_dependency_yields_a_session(
    app, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    app.state.session_factory = session_factory
    request = cast(Request, SimpleNamespace(app=app))
    generator = get_session(request)
    assert isinstance(generator, AsyncGenerator)
    session = await anext(generator)
    try:
        assert isinstance(session, AsyncSession)
    finally:
        await generator.aclose()


async def _wait_for_advisory_waiter(engine: AsyncEngine) -> None:
    """Poll pg_locks (up to 5s) until a backend waits on an advisory lock."""
    deadline = time.monotonic() + 5.0
    async with engine.connect() as conn:
        while True:
            waiting = (
                await conn.execute(
                    text(
                        "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted"
                    )
                )
            ).scalar_one()
            if waiting:
                return
            if time.monotonic() >= deadline:
                raise AssertionError("timed out waiting for an advisory-lock waiter")
            await asyncio.sleep(0.01)


async def test_concurrent_startup_migrations_serialise_on_advisory_lock(
    empty_database: AsyncEngine,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = db_module._run_alembic
    first_entered = asyncio.Event()
    release_first = asyncio.Event()
    events: list[str] = []

    async def recording_run_alembic(
        engine: AsyncEngine,
        cfg: Config,
        action: Callable[[Config, str], Any],
        revision: str,
    ) -> None:
        task = asyncio.current_task()
        assert task is not None
        label = task.get_name()
        if not (action is command.upgrade and revision == "head"):
            await original(engine, cfg, action, revision)
            return
        events.append(f"{label}:start")
        if label == "startup-first":
            first_entered.set()
            await release_first.wait()
        try:
            await original(engine, cfg, action, revision)
        finally:
            events.append(f"{label}:end")

    monkeypatch.setattr(db_module, "_run_alembic", recording_run_alembic)
    engine_a = create_engine(database_url)
    engine_b = create_engine(database_url)
    observer = create_engine(database_url)
    first: asyncio.Task[None] | None = None
    second: asyncio.Task[None] | None = None
    succeeded = False
    try:
        first = asyncio.create_task(init_db(database_url, engine=engine_a), name="startup-first")
        await asyncio.wait_for(first_entered.wait(), timeout=5)
        assert events == ["startup-first:start"]

        second = asyncio.create_task(init_db(database_url, engine=engine_b), name="startup-second")
        # Deterministically wait until the second starter is blocked on the
        # migration lock; it must not have entered the upgrade yet.
        await _wait_for_advisory_waiter(observer)
        assert events == ["startup-first:start"]
        assert not second.done()

        release_first.set()
        await asyncio.wait_for(asyncio.gather(first, second), timeout=10)
        assert events == [
            "startup-first:start",
            "startup-first:end",
            "startup-second:start",
            "startup-second:end",
        ]
        assert await _stamped_revisions(engine_a) == [_head_revision(database_url)]
        assert await _table_names(engine_a) == set(Base.metadata.tables) | {"alembic_version"}
        async with observer.connect() as conn:
            remaining = (
                await conn.execute(
                    text("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory'")
                )
            ).scalar_one()
        assert remaining == 0
        succeeded = True
    finally:
        release_first.set()
        for task in (first, second):
            if task is not None and not task.done():
                task.cancel()
        await asyncio.gather(
            *(task for task in (first, second) if task is not None),
            return_exceptions=True,
        )
        await engine_a.dispose()
        await engine_b.dispose()
        await observer.dispose()
        if not succeeded:
            await _restore_empty_database(database_url)


async def test_migration_lock_is_released_when_upgrade_fails(
    empty_database: AsyncEngine,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = db_module._run_alembic

    async def failing_run_alembic(
        engine: AsyncEngine,
        cfg: Config,
        action: Callable[[Config, str], Any],
        revision: str,
    ) -> None:
        if action is command.upgrade and revision == "head":
            raise RuntimeError("simulated migration failure")
        await original(engine, cfg, action, revision)

    monkeypatch.setattr(db_module, "_run_alembic", failing_run_alembic)
    engine = create_engine(database_url)
    observer = create_engine(database_url)
    try:
        with pytest.raises(RuntimeError, match="simulated migration failure"):
            await init_db(database_url, engine=engine)

        # A separate session can take the exact migration lock immediately:
        # the failed startup released it instead of leaking it in the pool.
        async with observer.connect() as conn:
            acquired = await conn.scalar(
                text("SELECT pg_try_advisory_lock(:key1, :key2)"),
                {"key1": MIGRATION_LOCK_KEY_1, "key2": MIGRATION_LOCK_KEY_2},
            )
            assert acquired is True
            released = await conn.scalar(
                text("SELECT pg_advisory_unlock(:key1, :key2)"),
                {"key1": MIGRATION_LOCK_KEY_1, "key2": MIGRATION_LOCK_KEY_2},
            )
            assert released is True
            await conn.commit()

        # The next startup proceeds cleanly to head.
        monkeypatch.setattr(db_module, "_run_alembic", original)
        await init_db(database_url, engine=engine)
        assert await _stamped_revisions(engine) == [_head_revision(database_url)]
        assert await _table_names(engine) == set(Base.metadata.tables) | {"alembic_version"}
    finally:
        await engine.dispose()
        await observer.dispose()


async def test_migration_unlock_failure_does_not_mask_upgrade_failure(
    empty_database: AsyncEngine,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Double fault: when the unlock also raises, the ORIGINAL upgrade
    failure must still surface; the unlock error is logged, not raised."""
    original_run = db_module._run_alembic

    async def failing_run_alembic(
        engine: AsyncEngine,
        cfg: Config,
        action: Callable[[Config, str], Any],
        revision: str,
    ) -> None:
        if action is command.upgrade and revision == "head":
            raise RuntimeError("simulated migration failure")
        await original_run(engine, cfg, action, revision)

    real_execute = AsyncConnection.execute

    async def flaky_execute(
        self: AsyncConnection, statement: Any, parameters: Any = None, *args: Any, **kwargs: Any
    ) -> Any:
        if "pg_advisory_unlock" in str(statement):
            raise RuntimeError("simulated unlock failure")
        return await real_execute(self, statement, parameters, *args, **kwargs)

    monkeypatch.setattr(db_module, "_run_alembic", failing_run_alembic)
    engine = create_engine(database_url)
    try:
        monkeypatch.setattr(AsyncConnection, "execute", flaky_execute)
        try:
            with caplog.at_level(logging.ERROR, logger="dispatch.db"):
                with pytest.raises(RuntimeError, match="simulated migration failure"):
                    await init_db(database_url, engine=engine)
        finally:
            monkeypatch.setattr(AsyncConnection, "execute", real_execute)
        assert any(
            "failed to release the startup migration advisory lock" in record.getMessage()
            for record in caplog.records
        )
        # Restore head so later tests see a migrated schema (sibling
        # pattern). Dispose first: the failed unlock leaked the session
        # lock on a pooled connection, and a fresh pool must not block
        # on it; closing the connections releases it.
        await engine.dispose()
        engine = create_engine(database_url)
        monkeypatch.setattr(db_module, "_run_alembic", original_run)
        await init_db(database_url, engine=engine)
        assert await _stamped_revisions(engine) == [_head_revision(database_url)]
    finally:
        await engine.dispose()


async def test_foreign_keys_are_enforced(db_session: AsyncSession) -> None:
    db_session.add(Session(user_id=999_999, token_hash="a" * 64, expires_at=utcnow()))
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()
