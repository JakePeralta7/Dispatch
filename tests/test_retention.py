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
from app.models import (
    ActivityEvent,
    InboxRead,
    SecurityEvent,
    Session,
    TemplateInstantiation,
    WebhookDelivery,
    WebhookSubscription,
)
from app.retention import (
    RetentionResult,
    purge_old_activity,
    purge_security_events,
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
    three_calls = asyncio.Event()

    async def flaky(factory: async_sessionmaker[AsyncSession], **kwargs: object) -> RetentionResult:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("boom")
        if calls >= 3:
            three_calls.set()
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
            await asyncio.wait_for(three_calls.wait(), timeout=5)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert calls >= 3
    assert "retention sweep failed" in caplog.text


# --- webhook delivery retention (E10 follow-up) ---------------------------------


async def _seed_webhook_subscription(db: AsyncSession, project) -> WebhookSubscription:
    row = WebhookSubscription(
        project_id=project.id,
        url="http://127.0.0.1:9/hook",
        secret_ciphertext="not-decrypted-by-retention",
        event_types=["task.created"],
        is_active=True,
    )
    db.add(row)
    await db.commit()
    return row


async def _seed_webhook_delivery(
    db: AsyncSession,
    subscription: WebhookSubscription,
    *,
    created_at: datetime,
    status: str = "succeeded",
    activity_id: int | None = None,
    replay_of_id: int | None = None,
) -> WebhookDelivery:
    row = WebhookDelivery(
        subscription_id=subscription.id,
        activity_id=activity_id,
        event_type="task.created",
        payload={"event": "task.created"},
        status=status,
        attempt_count=1,
        next_attempt_at=created_at,
        response_status=200,
        replay_of_id=replay_of_id,
        created_at=created_at,
        updated_at=created_at,
    )
    db.add(row)
    await db.commit()
    return row


async def _delivery_statuses(factory: async_sessionmaker[AsyncSession]) -> list[str]:
    async with factory() as db:
        rows = await db.scalars(select(WebhookDelivery.status).order_by(WebhookDelivery.id))
        return list(rows.all())


async def test_webhook_delivery_retention_prunes_old_finished_rows_only(
    session_factory: async_sessionmaker[AsyncSession],
    db_session: AsyncSession,
) -> None:
    workspace = await create_workspace(db_session)
    project, _board, _todo, _doing, _done = await create_seeded_project(db_session, workspace)
    subscription = await _seed_webhook_subscription(db_session, project)
    await _seed_webhook_delivery(
        db_session, subscription, created_at=_OLD, status="succeeded", activity_id=1
    )
    await _seed_webhook_delivery(
        db_session, subscription, created_at=_OLD, status="dead_letter", activity_id=2
    )
    await _seed_webhook_delivery(
        db_session, subscription, created_at=_OLD, status="pending", activity_id=3
    )
    await _seed_webhook_delivery(
        db_session, subscription, created_at=_RECENT, status="succeeded", activity_id=4
    )

    result = await run_retention_sweep(
        session_factory,
        retention_days=90,
        batch_size=2,
        max_per_run=100,
        webhook_delivery_days=30,
        webhook_delivery_max_per_subscription=0,
        now=_NOW,
    )

    assert result.webhook_deliveries_deleted == 2
    # The pending row is the outbox: never pruned. The recent row stays.
    assert await _delivery_statuses(session_factory) == ["pending", "succeeded"]


async def test_webhook_delivery_size_cap_keeps_newest_per_subscription(
    session_factory: async_sessionmaker[AsyncSession],
    db_session: AsyncSession,
) -> None:
    workspace = await create_workspace(db_session)
    project, _board, _todo, _doing, _done = await create_seeded_project(db_session, workspace)
    subscription = await _seed_webhook_subscription(db_session, project)
    for index in range(5):
        await _seed_webhook_delivery(
            db_session,
            subscription,
            created_at=_RECENT,
            status="succeeded",
            activity_id=100 + index,
        )
    await _seed_webhook_delivery(
        db_session, subscription, created_at=_RECENT, status="pending", activity_id=999
    )

    result = await run_retention_sweep(
        session_factory,
        retention_days=0,
        batch_size=2,
        max_per_run=100,
        webhook_delivery_days=0,
        webhook_delivery_max_per_subscription=3,
        now=_NOW,
    )

    assert result.webhook_deliveries_deleted == 2
    async with session_factory() as db:
        remaining = list(
            (
                await db.scalars(select(WebhookDelivery.activity_id).order_by(WebhookDelivery.id))
            ).all()
        )
    # Newest three finished rows plus the untouched pending outbox row.
    assert remaining == [102, 103, 104, 999]


async def test_webhook_delivery_retention_zero_disables_both_bounds(
    session_factory: async_sessionmaker[AsyncSession],
    db_session: AsyncSession,
) -> None:
    workspace = await create_workspace(db_session)
    project, _board, _todo, _doing, _done = await create_seeded_project(db_session, workspace)
    subscription = await _seed_webhook_subscription(db_session, project)
    for index in range(3):
        await _seed_webhook_delivery(
            db_session,
            subscription,
            created_at=_OLD,
            status="succeeded",
            activity_id=200 + index,
        )

    result = await run_retention_sweep(
        session_factory,
        retention_days=0,
        batch_size=10,
        max_per_run=100,
        webhook_delivery_days=0,
        webhook_delivery_max_per_subscription=0,
        now=_NOW,
    )

    assert result.webhook_deliveries_deleted == 0
    assert len(await _delivery_statuses(session_factory)) == 3


async def test_webhook_delivery_retention_prunes_an_original_with_two_replays(
    session_factory: async_sessionmaker[AsyncSession],
    db_session: AsyncSession,
) -> None:
    """M3 regression: ON DELETE SET NULL + the dedupe index used to wedge this.

    A replay copies its original's (subscription_id, activity_id); deleting the
    original nulled every replay's replay_of_id and the second one collided on
    the partial unique index. With ON DELETE CASCADE the whole replay group
    goes atomically and the sweep completes.
    """
    workspace = await create_workspace(db_session)
    project, _board, _todo, _doing, _done = await create_seeded_project(db_session, workspace)
    subscription = await _seed_webhook_subscription(db_session, project)
    original = await _seed_webhook_delivery(
        db_session, subscription, created_at=_OLD, status="succeeded", activity_id=300
    )
    for _index in range(2):
        await _seed_webhook_delivery(
            db_session,
            subscription,
            created_at=_OLD,
            status="succeeded",
            activity_id=300,
            replay_of_id=original.id,
        )

    # batch_size=1 forces a second sweep round after the cascading delete.
    result = await run_retention_sweep(
        session_factory,
        retention_days=0,
        batch_size=1,
        max_per_run=100,
        webhook_delivery_days=30,
        webhook_delivery_max_per_subscription=0,
        now=_NOW,
    )

    # Bottom-up leaf pruning: two replays, then the original, in separate
    # batches -- no cascade from a non-leaf row, so a pending replay could
    # never be swept away by its original.
    assert result.webhook_deliveries_deleted == 3
    assert await _delivery_statuses(session_factory) == []


async def test_retention_never_prunes_an_original_with_a_pending_replay(
    session_factory: async_sessionmaker[AsyncSession],
    db_session: AsyncSession,
) -> None:
    """M4 regression: CASCADE must not let pruning delete a pending replay."""
    workspace = await create_workspace(db_session)
    project, _board, _todo, _doing, _done = await create_seeded_project(db_session, workspace)
    subscription = await _seed_webhook_subscription(db_session, project)
    original = await _seed_webhook_delivery(
        db_session, subscription, created_at=_OLD, status="succeeded", activity_id=400
    )
    pending_replay = await _seed_webhook_delivery(
        db_session,
        subscription,
        created_at=_OLD,
        status="pending",
        activity_id=400,
        replay_of_id=original.id,
    )

    result = await run_retention_sweep(
        session_factory,
        retention_days=0,
        batch_size=10,
        max_per_run=100,
        webhook_delivery_days=30,
        webhook_delivery_max_per_subscription=0,
        now=_NOW,
    )

    assert result.webhook_deliveries_deleted == 0
    await db_session.refresh(original)
    await db_session.refresh(pending_replay)
    assert original.status == "succeeded"
    assert pending_replay.status == "pending"

    # Once the replay is terminal the group is prunable bottom-up.
    pending_replay.status = "succeeded"
    await db_session.commit()
    # batch_size=1 lets the bottom-up loop prune the replay and then the
    # now-childless original in the same sweep.
    result = await run_retention_sweep(
        session_factory,
        retention_days=0,
        batch_size=1,
        max_per_run=100,
        webhook_delivery_days=30,
        webhook_delivery_max_per_subscription=0,
        now=_NOW,
    )
    assert result.webhook_deliveries_deleted == 2
    assert await _delivery_statuses(session_factory) == []


async def test_expired_template_instantiation_ledger_is_purged(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as db:
        db.add_all(
            [
                TemplateInstantiation(
                    scope_hash="a" * 64,
                    key_hash="b" * 64,
                    fingerprint="c" * 64,
                    response_status=201,
                    response_body={},
                    expires_at=_NOW - timedelta(days=1),
                    created_at=_NOW - timedelta(days=8),
                ),
                TemplateInstantiation(
                    scope_hash="d" * 64,
                    key_hash="e" * 64,
                    fingerprint="f" * 64,
                    response_status=201,
                    response_body={},
                    expires_at=_NOW + timedelta(days=1),
                    created_at=_NOW,
                ),
            ]
        )
        await db.commit()

    result = await run_retention_sweep(session_factory, retention_days=90, now=_NOW)
    assert result.template_instantiations_deleted == 1

    async with session_factory() as db:
        remaining = (await db.scalars(select(TemplateInstantiation.key_hash))).all()
    assert remaining == ["e" * 64]


async def test_security_event_sweep_honours_horizon_bounds_and_opt_out(
    db_session: AsyncSession,
) -> None:
    """Security audit rows are swept like the other finite tables."""
    old = _NOW - timedelta(days=400)
    for index in range(3):
        db_session.add(
            SecurityEvent(
                event_type="auth.login",
                outcome="success",
                detail={"index": index},
                created_at=old,
                updated_at=old,
            )
        )
    db_session.add(
        SecurityEvent(
            event_type="auth.login",
            outcome="success",
            detail={"index": "recent"},
            created_at=_RECENT,
            updated_at=_RECENT,
        )
    )
    await db_session.commit()

    retained = await purge_security_events(
        db_session,
        now=_NOW,
        retention_days=0,
        batch_size=2,
        max_per_run=10,
    )
    assert retained == 0

    deleted = await purge_security_events(
        db_session,
        now=_NOW,
        retention_days=365,
        batch_size=2,
        max_per_run=10,
    )
    assert deleted == 3
    remaining = list((await db_session.scalars(select(SecurityEvent))).all())
    assert len(remaining) == 1
    assert remaining[0].detail == {"index": "recent"}
    assert (
        await purge_security_events(
            db_session,
            now=_NOW,
            retention_days=365,
            batch_size=2,
            max_per_run=10,
        )
        == 0
    )
