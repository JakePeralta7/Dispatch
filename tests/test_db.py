from __future__ import annotations

from collections.abc import AsyncGenerator
from types import SimpleNamespace
from typing import cast

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi import Request
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from alembic import command
from app.db import BASELINE_REVISION, Base, alembic_config, get_session, init_db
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


async def test_foreign_keys_are_enforced(db_session: AsyncSession) -> None:
    db_session.add(Session(user_id=999_999, token_hash="a" * 64, expires_at=utcnow()))
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()
