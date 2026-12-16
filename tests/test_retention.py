"""Finite-retention sweeps (DP8): bounded activity/inbox/session deletes.

Seeded rows carry explicit timestamps around a fixed "now" so the
90-day horizon, the expiry predicate, the batch/per-run bounds, and
idempotent re-runs are pinned exactly against real PostgreSQL.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.models import ActivityEvent, InboxRead, Session
from app.retention import (
    RetentionResult,
    purge_old_activity,
    retention_loop,
    run_retention_sweep,
    start_retention_task,
)
from tests.api_helpers import (
    create_seeded_project,
    create_task,
    create_user,
    create_workspace,
)

_NOW = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
_OLD = _NOW - timedelta(days=100)
_RECENT = _NOW - timedelta(days=10)
_BOUNDARY = _NOW - timedelta(days=90)


def _token_hash(label: str) -> str:
    return hashlib.sha256(f"retention-session-{label}".encode()).hexdigest()


async def _seed_activity(
    db: AsyncSession,
    *,
    workspace_id: int,
    project_id: int,
    task_id: int,
    actor_id: int,
    created_at: datetime,
    verb: str = "task.created",
) -> ActivityEvent:
    row = ActivityEvent(
        workspace_id=workspace_id,
        project_id=project_id,
        task_id=task_id,
        actor_id=actor_id,
        verb=verb,
        changes={"seed": verb},
        created_at=created_at,
        updated_at=created_at,
    )
    db.add(row)
    await db.commit()
    return row


async def _seed_receipt(db: AsyncSession, user_id: int, activity_id: int, at: datetime) -> None:
    db.add(
        InboxRead(
            user_id=user_id,
            activity_id=activity_id,
            created_at=at,
            updated_at=at,
        )
    )
    await db.commit()


async def _seed_session(
    db: AsyncSession,
    user_id: int,
    label: str,
    *,
    expires_at: datetime,
    revoked_at: datetime | None = None,
) -> Session:
    row = Session(
        user_id=user_id,
        token_hash=_token_hash(label),
        last_seen_at=_NOW - timedelta(days=1),
        expires_at=expires_at,
        revoked_at=revoked_at,
    )
    db.add(row)
    await db.commit()
    return row


async def _activity_ids(factory: async_sessionmaker[AsyncSession]) -> set[int]:
    async with factory() as db:
        rows = await db.scalars(select(ActivityEvent.id))
        return set(rows.all())


async def _receipt_keys(factory: async_sessionmaker[AsyncSession]) -> set[tuple[int, int]]:
    async with factory() as db:
        rows = await db.execute(select(InboxRead.user_id, InboxRead.activity_id))
        return {(int(user_id), int(activity_id)) for user_id, activity_id in rows.all()}


async def _session_labels(factory: async_sessionmaker[AsyncSession]) -> set[str]:
    async with factory() as db:
        rows = await db.scalars(select(Session.token_hash))
        hashes = set(rows.all())
    return {
        label
        for label in ("live", "expired", "revoked-live", "revoked-expired")
        if _token_hash(label) in hashes
    }


async def _orphan_receipt_count(factory: async_sessionmaker[AsyncSession]) -> int:
    async with factory() as db:
        orphan = exists(select(1).where(ActivityEvent.id == InboxRead.activity_id))
        rows = await db.scalars(select(InboxRead).where(~orphan))
        return len(rows.all())


async def test_sweep_deletes_only_old_activity_receipts_and_expired_sessions(
    session_factory: async_sessionmaker[AsyncSession],
    db_session: AsyncSession,
) -> None:
    actor = await create_user(db_session, "retention-actor")
    watcher = await create_user(db_session, "retention-watcher")
    workspace = await create_workspace(db_session)
    project, _board, todo, _doing, _done = await create_seeded_project(db_session, workspace)
    task = await create_task(db_session, project, todo, actor)
    old_read = await _seed_activity(
        db_session,
        workspace_id=workspace.id,
        project_id=project.id,
        task_id=task.id,
        actor_id=actor.id,
        created_at=_OLD,
    )
    await _seed_activity(
        db_session,
        workspace_id=workspace.id,
        project_id=project.id,
        task_id=task.id,
        actor_id=actor.id,
        created_at=_OLD,
        verb="task.moved",
    )  # unread, ages out
    recent = await _seed_activity(
        db_session,
        workspace_id=workspace.id,
        project_id=project.id,
        task_id=task.id,
        actor_id=actor.id,
        created_at=_RECENT,
    )
    boundary = await _seed_activity(
        db_session,
        workspace_id=workspace.id,
        project_id=project.id,
        task_id=task.id,
        actor_id=actor.id,
        created_at=_BOUNDARY,
    )
    # Two receipts on the old-read row, one marked read *recently*: the
    # receipt follows its activity, never its own age.
    await _seed_receipt(db_session, actor.id, old_read.id, _RECENT)
    await _seed_receipt(db_session, watcher.id, old_read.id, _OLD)
    await _seed_receipt(db_session, watcher.id, recent.id, _RECENT)
    await _seed_session(db_session, actor.id, "live", expires_at=_NOW + timedelta(days=1))
    await _seed_session(db_session, actor.id, "expired", expires_at=_NOW - timedelta(days=1))
    await _seed_session(
        db_session,
        actor.id,
        "revoked-live",
        expires_at=_NOW + timedelta(days=1),
        revoked_at=_NOW - timedelta(hours=1),
    )
    await _seed_session(
        db_session,
        actor.id,
        "revoked-expired",
        expires_at=_NOW - timedelta(days=1),
        revoked_at=_NOW - timedelta(days=2),
    )

    # batch_size=1 forces the loop-until-caught-up path across batches.
    result = await run_retention_sweep(
        session_factory,
        retention_days=90,
        batch_size=1,
        max_per_run=100,
        now=_NOW,
    )

    assert result == RetentionResult(activity_deleted=2, inbox_read_deleted=2, sessions_deleted=2)
    assert await _activity_ids(session_factory) == {recent.id, boundary.id}
    assert await _receipt_keys(session_factory) == {(watcher.id, recent.id)}
    assert await _orphan_receipt_count(session_factory) == 0
    # Only absolutely-expired sessions go; live and revoked-but-unexpired stay.
    assert await _session_labels(session_factory) == {"live", "revoked-live"}


async def test_per_run_bound_leaves_remainder_and_next_run_progresses(
    session_factory: async_sessionmaker[AsyncSession],
    db_session: AsyncSession,
) -> None:
    actor = await create_user(db_session, "retention-bound-actor")
    workspace = await create_workspace(db_session)
    project, _board, todo, _doing, _done = await create_seeded_project(db_session, workspace)
    task = await create_task(db_session, project, todo, actor)
    olds = [
        await _seed_activity(
            db_session,
            workspace_id=workspace.id,
            project_id=project.id,
            task_id=task.id,
            actor_id=actor.id,
            created_at=_OLD,
            verb=f"seed.{index}",
        )
        for index in range(5)
    ]
    recent = await _seed_activity(
        db_session,
        workspace_id=workspace.id,
        project_id=project.id,
        task_id=task.id,
        actor_id=actor.id,
        created_at=_RECENT,
    )

    first = await run_retention_sweep(
        session_factory, retention_days=90, batch_size=2, max_per_run=3, now=_NOW
    )
    assert first.activity_deleted == 3
    remaining = await _activity_ids(session_factory)
    assert recent.id in remaining
    assert len(remaining) == 3  # 2 old left + the recent row

    second = await run_retention_sweep(
        session_factory, retention_days=90, batch_size=2, max_per_run=3, now=_NOW
    )
    assert second.activity_deleted == 2
    assert await _activity_ids(session_factory) == {recent.id}
    assert {row.id for row in olds}.isdisjoint(await _activity_ids(session_factory))


async def test_sweep_is_idempotent_on_rerun(
    session_factory: async_sessionmaker[AsyncSession],
    db_session: AsyncSession,
) -> None:
    actor = await create_user(db_session, "retention-idem-actor")
    workspace = await create_workspace(db_session)
    project, _board, todo, _doing, _done = await create_seeded_project(db_session, workspace)
    task = await create_task(db_session, project, todo, actor)
    old = await _seed_activity(
        db_session,
        workspace_id=workspace.id,
        project_id=project.id,
        task_id=task.id,
        actor_id=actor.id,
        created_at=_OLD,
    )
    await _seed_receipt(db_session, actor.id, old.id, _OLD)
    await _seed_session(db_session, actor.id, "expired", expires_at=_NOW - timedelta(days=1))

    first = await run_retention_sweep(session_factory, retention_days=90, now=_NOW)
    assert first.activity_deleted == 1
    assert first.inbox_read_deleted == 1
    assert first.sessions_deleted == 1

    second = await run_retention_sweep(session_factory, retention_days=90, now=_NOW)
    assert second == RetentionResult()
    assert await _activity_ids(session_factory) == set()
    assert await _receipt_keys(session_factory) == set()
    assert await _orphan_receipt_count(session_factory) == 0


async def test_zero_days_retains_activity_but_sessions_still_purge(
    session_factory: async_sessionmaker[AsyncSession],
    db_session: AsyncSession,
) -> None:
    actor = await create_user(db_session, "retention-zero-actor")
    workspace = await create_workspace(db_session)
    project, _board, todo, _doing, _done = await create_seeded_project(db_session, workspace)
    task = await create_task(db_session, project, todo, actor)
    old = await _seed_activity(
        db_session,
        workspace_id=workspace.id,
        project_id=project.id,
        task_id=task.id,
        actor_id=actor.id,
        created_at=_OLD,
    )
    await _seed_session(db_session, actor.id, "expired", expires_at=_NOW - timedelta(days=1))

    async with session_factory() as db:
        assert await purge_old_activity(
            db, now=_NOW, retention_days=0, batch_size=10, max_per_run=10
        ) == (0, 0)

    result = await run_retention_sweep(session_factory, retention_days=0, now=_NOW)
    assert result.activity_deleted == 0
    assert result.sessions_deleted == 1
    assert await _activity_ids(session_factory) == {old.id}


def test_retention_settings_default_on_with_dp8_horizon(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for key in (
        "DISPATCH_RETENTION_ENABLED",
        "DISPATCH_RETENTION_ACTIVITY_DAYS",
        "DISPATCH_RETENTION_INTERVAL_SECONDS",
        "DISPATCH_RETENTION_BATCH_SIZE",
        "DISPATCH_RETENTION_MAX_PER_RUN",
    ):
        monkeypatch.delenv(key, raising=False)
    settings = Settings()
    assert settings.retention_enabled is True
    assert settings.retention_activity_days == 90
    assert settings.retention_interval_seconds == 900
    assert settings.retention_batch_size == 500
    assert settings.retention_max_per_run == 5000

    # Runtime env vars are no longer live configuration for the bootstrap
    # Settings; stored settings overlaid by the settings service own them.
    monkeypatch.setenv("DISPATCH_RETENTION_ENABLED", "false")
    monkeypatch.setenv("DISPATCH_RETENTION_ACTIVITY_DAYS", "45")
    monkeypatch.setenv("DISPATCH_RETENTION_BATCH_SIZE", "25")
    ignored = Settings()
    assert ignored.retention_enabled is True
    assert ignored.retention_activity_days == 90
    assert ignored.retention_batch_size == 500
    overridden = Settings(
        retention_enabled=False,
        retention_activity_days=45,
        retention_batch_size=25,
    )
    assert overridden.retention_enabled is False
    assert overridden.retention_activity_days == 45
    assert overridden.retention_batch_size == 25


async def test_disabled_setting_starts_no_retention_task(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    disabled = Settings(retention_enabled=False)
    assert start_retention_task(session_factory, disabled) is None

    enabled = Settings(retention_interval_seconds=60)
    task = start_retention_task(session_factory, enabled)
    assert task is not None
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_retention_loop_retries_after_failure(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    calls = 0

    async def flaky(factory: async_sessionmaker[AsyncSession], **kwargs: object) -> RetentionResult:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("boom")
        return RetentionResult()

    monkeypatch.setattr("app.retention.run_retention_sweep", flaky)
    task = asyncio.create_task(
        retention_loop(
            session_factory,
            interval_seconds=0,
            retention_days=90,
            batch_size=1,
            max_per_run=1,
        )
    )
    try:
        with caplog.at_level(logging.ERROR, logger="dispatch.retention"):
            for _ in range(200):
                if calls >= 3:
                    break
                await asyncio.sleep(0.01)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert calls >= 3
    assert "retention sweep failed" in caplog.text
