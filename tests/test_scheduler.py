"""Scheduler, recurrence and reminder contracts against real PostgreSQL.

Covers the E09 acceptance surface: recurring task generation exactly once
(including reopen/re-complete), timezone-aware next dates, UNTIL
deactivation, idempotent reminder jobs feeding the existing inbox,
retry/dead-letter accounting, advisory-lock leadership and the instance-admin
visibility endpoints with the usual 404/403 gates.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import select, text

from app.config import Settings
from app.models import (
    ActivityEvent,
    SchedulerJob,
    Task,
    TaskAssignee,
    TaskRecurrence,
    TaskRecurrenceOccurrence,
    TaskReminder,
    utcnow,
)
from app.scheduler import (
    SchedulerState,
    _backoff,
    acquire_leadership,
    leadership_held,
    reclaim_stale_jobs,
    release_leadership,
    run_one_job,
    run_scheduler_tick,
    scheduler_loop,
)
from app.services.reminders import reminder_kinds, reminder_window_days, scan_due_reminders
from tests.api_helpers import (
    add_project_member,
    add_workspace_member,
    create_seeded_project,
    create_user,
    create_workspace,
)

NOW = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)


async def _env(db_session, *, name: str = "Sched"):
    owner = await create_user(db_session, f"owner-{name.lower()}")
    member = await create_user(db_session, f"member-{name.lower()}")
    viewer = await create_user(db_session, f"viewer-{name.lower()}")
    outsider = await create_user(db_session, f"outsider-{name.lower()}")
    admin = await create_user(db_session, f"admin-{name.lower()}", is_instance_admin=True)
    workspace = await create_workspace(db_session, name=name)
    for user, role in ((owner, "owner"), (member, "member"), (viewer, "viewer")):
        await add_workspace_member(db_session, workspace, user, role)
    project, _board, todo, doing, done = await create_seeded_project(
        db_session, workspace, name=f"{name} Project", key_prefix="SCH"
    )
    for user, role in ((owner, "owner"), (member, "member"), (viewer, "viewer")):
        await add_project_member(db_session, project, user, role)
    return {
        "owner": owner,
        "member": member,
        "viewer": viewer,
        "outsider": outsider,
        "admin": admin,
        "workspace": workspace,
        "project": project,
        "todo": todo,
        "doing": doing,
        "done": done,
    }


async def _create_task(client, project, **fields: Any) -> dict[str, Any]:
    body = {"title": "Recurring task", **fields}
    response = await client.post(f"/api/v1/projects/{project.id}/tasks", json=body)
    assert response.status_code == 201, response.text
    return response.json()


async def _patch(client, task: dict[str, Any], **fields: Any) -> dict[str, Any]:
    version = fields.pop("version", task["version"])
    response = await client.patch(
        f"/api/v1/tasks/{task['id']}", json={**fields, "version": version}
    )
    assert response.status_code == 200, response.text
    return response.json()


async def _tasks(db_session, project) -> list[Task]:
    # populate_existing refreshes the identity map without expiring shared
    # objects the HTTP override still holds (expire_all would force sync IO).
    return list(
        (
            await db_session.scalars(
                select(Task)
                .where(Task.project_id == project.id)
                .order_by(Task.id)
                .execution_options(populate_existing=True)
            )
        ).all()
    )


def test_reminder_window_and_kind_selection() -> None:
    today = date(2026, 6, 15)
    assert reminder_window_days(0) == 0
    assert reminder_window_days(1) == 1
    assert reminder_window_days(1441) == 2
    assert reminder_kinds(
        due_date=today + timedelta(days=1), today=today, lead_minutes=1440, overdue_enabled=True
    ) == ["due_soon"]
    assert reminder_kinds(
        due_date=today - timedelta(days=1), today=today, lead_minutes=1440, overdue_enabled=True
    ) == ["overdue"]
    assert reminder_kinds(due_date=today, today=today, lead_minutes=0, overdue_enabled=True) == []
    assert (
        reminder_kinds(
            due_date=today - timedelta(days=1), today=today, lead_minutes=0, overdue_enabled=False
        )
        == []
    )
    assert (
        reminder_kinds(
            due_date=today + timedelta(days=3), today=today, lead_minutes=1440, overdue_enabled=True
        )
        == []
    )


# --- recurrence API -----------------------------------------------------------


async def test_recurrence_crud_versioning_and_visibility(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        task = await _create_task(client, env["project"], due_date="2026-07-01")

        missing = await client.get(f"/api/v1/tasks/{task['id']}/recurrence")
        assert missing.status_code == 404

        created = await client.put(
            f"/api/v1/tasks/{task['id']}/recurrence",
            json={
                "version": task["version"],
                "freq": "weekly",
                "weekdays": [1, 3],
                "timezone": "Europe/Berlin",
            },
        )
        assert created.status_code == 200, created.text
        rule = created.json()
        assert rule["freq"] == "weekly"
        assert rule["weekdays"] == [1, 3]
        assert rule["rrule"] == "FREQ=WEEKLY;BYDAY=MO,WE"
        assert rule["timezone"] == "Europe/Berlin"

        fetched = await client.get(f"/api/v1/tasks/{task['id']}/recurrence")
        assert fetched.status_code == 200
        assert fetched.json()["id"] == rule["id"]

        stale = await client.put(
            f"/api/v1/tasks/{task['id']}/recurrence",
            json={"version": task["version"], "freq": "daily"},
        )
        assert stale.status_code == 409, stale.text
        assert stale.json()["code"] == "version_conflict"

        invalid = await client.put(
            f"/api/v1/tasks/{task['id']}/recurrence",
            json={"version": task["version"] + 1, "rrule": "FREQ=DAILY;COUNT=3"},
        )
        assert invalid.status_code == 422, invalid.text
        assert invalid.json()["code"] == "invalid_recurrence"

        current = await client.get(f"/api/v1/tasks/{task['id']}")
        removed = await client.delete(
            f"/api/v1/tasks/{task['id']}/recurrence?version={current.json()['version']}"
        )
        assert removed.status_code == 204, removed.text

    async with authed_client(env["viewer"]) as client:
        denied = await client.put(
            f"/api/v1/tasks/{task['id']}/recurrence",
            json={"version": 1, "freq": "daily"},
        )
        assert denied.status_code == 403, denied.text
    async with authed_client(env["outsider"]) as client:
        hidden = await client.get(f"/api/v1/tasks/{task['id']}/recurrence")
        assert hidden.status_code == 404, hidden.text


async def test_task_create_accepts_recurrence_and_reminder_override(
    authed_client, db_session
) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        task = await _create_task(
            client,
            env["project"],
            due_date="2026-07-01",
            reminder_lead_minutes=60,
            recurrence={"rrule": "FREQ=MONTHLY;BYMONTHDAY=1,15", "timezone": "UTC"},
        )
        assert task["reminder_lead_minutes"] == 60
        rule = await client.get(f"/api/v1/tasks/{task['id']}/recurrence")
        assert rule.status_code == 200
        assert rule.json()["month_days"] == [1, 15]
        patched = await _patch(client, task, reminder_lead_minutes=0)
        assert patched["reminder_lead_minutes"] == 0


# --- exactly-once generation --------------------------------------------------


async def test_completion_generates_one_successor_and_never_duplicates(
    authed_client, db_session
) -> None:
    env = await _env(db_session)
    today = utcnow().date()
    due = today + timedelta(days=2)
    async with authed_client(env["owner"]) as client:
        task = await _create_task(
            client,
            env["project"],
            due_date=due.isoformat(),
            start_date=(due - timedelta(days=1)).isoformat(),
            recurrence={"freq": "daily", "timezone": "UTC"},
        )
        completed = await _patch(client, task, status_id=env["done"].id)
        assert completed["completed_at"] is not None

        tasks = await _tasks(db_session, env["project"])
        assert len(tasks) == 2
        successor = tasks[1]
        assert successor.id != task["id"]
        assert successor.due_date == due + timedelta(days=1)
        assert successor.start_date == due  # same one-day span
        assert successor.status_id == env["todo"].id
        assert successor.completed_at is None
        rule = await db_session.scalar(
            select(TaskRecurrence).where(TaskRecurrence.task_id == successor.id)
        )
        assert rule is not None
        source_rule = await client.get(f"/api/v1/tasks/{task['id']}/recurrence")
        assert source_rule.status_code == 404

        # Reopen and complete again: the series moved on, so nothing new.
        reopened = await _patch(client, completed, status_id=env["todo"].id)
        await _patch(client, reopened, status_id=env["done"].id)
        assert len(await _tasks(db_session, env["project"])) == 2


async def test_successor_keeps_the_full_assignee_set(authed_client, db_session) -> None:
    env = await _env(db_session)
    today = utcnow().date()
    async with authed_client(env["owner"]) as client:
        task = await _create_task(
            client,
            env["project"],
            due_date=(today + timedelta(days=1)).isoformat(),
            assignees=[env["member"].id, env["viewer"].id],
            assignee_id=env["viewer"].id,
            recurrence={"freq": "daily", "timezone": "UTC"},
        )
        completed = await _patch(client, task, status_id=env["done"].id)
        assert completed["completed_at"] is not None

    tasks = await _tasks(db_session, env["project"])
    successor = next(row for row in tasks if row.id != task["id"])
    assert successor.assignee_id == env["viewer"].id
    rows = (
        (
            await db_session.execute(
                select(TaskAssignee)
                .where(TaskAssignee.task_id == successor.id)
                .order_by(TaskAssignee.user_id)
            )
        )
        .scalars()
        .all()
    )
    assert [row.user_id for row in rows] == sorted([env["member"].id, env["viewer"].id])
    assert {row.user_id for row in rows if row.is_primary} == {env["viewer"].id}


async def test_completion_uses_late_date_and_until_deactivates(
    authed_client, db_session, monkeypatch
) -> None:
    env = await _env(db_session)
    # Pin the materialiser clock: the real clock before 09:00 UTC would make
    # "next daily occurrence" today, not tomorrow.
    fixed_now = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)
    monkeypatch.setattr("app.services.tasks.materialize.utcnow", lambda: fixed_now)
    today = fixed_now.date()
    async with authed_client(env["owner"]) as client:
        late = await _create_task(
            client,
            env["project"],
            title="Late daily",
            due_date=(today - timedelta(days=5)).isoformat(),
            recurrence={"freq": "daily", "timezone": "UTC"},
        )
        await _patch(client, late, status_id=env["done"].id)
        successors = [
            task for task in await _tasks(db_session, env["project"]) if task.id != late["id"]
        ]
        assert len(successors) == 1
        assert successors[0].due_date is not None and successors[0].due_date > today

        until = await _create_task(
            client,
            env["project"],
            title="Ends today",
            due_date=today.isoformat(),
            recurrence={"freq": "daily", "until_date": today.isoformat(), "timezone": "UTC"},
        )
        await _patch(client, until, status_id=env["done"].id)
        closed = await db_session.scalar(
            select(TaskRecurrence)
            .where(TaskRecurrence.task_id == until["id"])
            .execution_options(populate_existing=True)
        )
        assert closed is not None and closed.is_active is False
        titles = [task.title for task in await _tasks(db_session, env["project"])]
        assert titles.count("Ends today") == 1


# --- reminders ----------------------------------------------------------------


async def test_reminder_scan_is_idempotent_and_delivers_to_inbox(
    authed_client, db_session, session_factory
) -> None:
    env = await _env(db_session)
    settings = Settings()
    tomorrow = NOW.date() + timedelta(days=1)
    yesterday = NOW.date() - timedelta(days=1)
    async with authed_client(env["owner"]) as client:
        due_soon = await _create_task(
            client,
            env["project"],
            title="Due soon",
            due_date=tomorrow.isoformat(),
            assignee_id=env["owner"].id,
        )
        overdue = await _create_task(
            client,
            env["project"],
            title="Overdue",
            due_date=yesterday.isoformat(),
            assignee_id=env["owner"].id,
        )
        await _create_task(
            client,
            env["project"],
            title="Muted",
            due_date=tomorrow.isoformat(),
            reminder_lead_minutes=0,
        )

    first = await scan_due_reminders(db_session, settings, now=NOW)
    assert first == 2  # due_soon + overdue; the muted task enqueues nothing
    assert await scan_due_reminders(db_session, settings, now=NOW) == 0

    jobs = list((await db_session.scalars(select(SchedulerJob).order_by(SchedulerJob.id))).all())
    assert {job.payload["task_id"] for job in jobs} == {due_soon["id"], overdue["id"]}

    while await run_one_job(session_factory, now=NOW) is not None:
        pass

    delivered = list(
        (
            await db_session.scalars(select(TaskReminder).execution_options(populate_existing=True))
        ).all()
    )
    assert {(row.task_id, row.kind) for row in delivered} == {
        (due_soon["id"], "due_soon"),
        (overdue["id"], "overdue"),
    }
    verbs = set(
        (
            await db_session.scalars(
                select(ActivityEvent.verb).where(
                    ActivityEvent.task_id.in_([due_soon["id"], overdue["id"]])
                )
            )
        ).all()
    )
    assert {"task.due_soon", "task.overdue"} <= verbs
    jobs = list(
        (
            await db_session.scalars(select(SchedulerJob).execution_options(populate_existing=True))
        ).all()
    )
    assert all(job.status == "succeeded" for job in jobs)

    async with authed_client(env["owner"]) as client:
        inbox = await client.get("/api/v1/inbox?limit=50")
    assert inbox.status_code == 200, inbox.text
    assert {"task.due_soon", "task.overdue"} <= {entry["verb"] for entry in inbox.json()["items"]}


async def test_completed_task_gets_no_reminder(authed_client, db_session) -> None:
    env = await _env(db_session)
    tomorrow = NOW.date() + timedelta(days=1)
    async with authed_client(env["owner"]) as client:
        task = await _create_task(client, env["project"], due_date=tomorrow.isoformat())
        await _patch(client, task, status_id=env["done"].id)
    assert await scan_due_reminders(db_session, Settings(), now=NOW) == 0


# --- retries, dead letters and admin visibility --------------------------------


async def test_failed_job_dead_letters_and_admin_can_retry(
    authed_client, db_session, session_factory
) -> None:
    env = await _env(db_session)
    broken = SchedulerJob(
        kind="task.reminder",
        status="pending",
        run_at=NOW,
        payload={"not": "a reminder"},
        attempts=0,
        max_attempts=1,
    )
    db_session.add(broken)
    await db_session.commit()
    broken_id = broken.id

    outcome = await run_one_job(session_factory, now=NOW)
    assert outcome == ("dead_letter", False, True)
    row = await db_session.scalar(
        select(SchedulerJob)
        .where(SchedulerJob.id == broken_id)
        .execution_options(populate_existing=True)
    )
    assert row is not None and row.status == "dead_letter" and row.last_error

    async with authed_client(env["admin"]) as client:
        status = await client.get("/api/v1/admin/scheduler/status")
        assert status.status_code == 200, status.text
        assert status.json()["dead_letter"] == 1
        jobs = await client.get("/api/v1/admin/scheduler/jobs?status=dead_letter")
        assert jobs.status_code == 200
        assert [job["id"] for job in jobs.json()["items"]] == [broken_id]
        retried = await client.post(f"/api/v1/admin/scheduler/jobs/{broken_id}/retry")
        assert retried.status_code == 200, retried.text
        assert retried.json()["status"] == "pending"
        again = await client.post(f"/api/v1/admin/scheduler/jobs/{broken_id}/retry")
        assert again.status_code == 409, again.text

    async with authed_client(env["member"]) as client:
        denied = await client.get("/api/v1/admin/scheduler/status")
        assert denied.status_code == 403, denied.text


async def test_scheduler_tick_processes_reminders_once(
    authed_client, db_session, session_factory
) -> None:
    env = await _env(db_session)
    tomorrow = NOW.date() + timedelta(days=1)
    async with authed_client(env["owner"]) as client:
        await _create_task(client, env["project"], due_date=tomorrow.isoformat())
    first = await run_scheduler_tick(session_factory, Settings(), now=NOW)
    assert first.reminders_enqueued == 1
    assert first.jobs_succeeded == 1
    second = await run_scheduler_tick(session_factory, Settings(), now=NOW)
    assert second.reminders_enqueued == 0
    assert second.jobs_claimed == 0


async def test_scheduler_loop_reloads_settings_every_tick(
    monkeypatch, session_factory, db_engine
) -> None:
    """M-2: SMTP/runtime settings refresh while leadership is held, not once."""
    reloads: list[str] = []
    observed: list[str] = []

    async def fake_reload(factory, settings):
        reloads.append(settings.smtp_host)
        # Keep the tick interval at zero so the loop's sleep is deterministic
        # instead of waiting the production default 15 s between ticks.
        return settings.model_copy(
            update={
                "smtp_host": f"host-{len(reloads)}",
                "scheduler_interval_seconds": 0,
            }
        )

    async def fake_held(connection):
        return True

    async def fake_tick(factory, settings, *, now=None, state=None, event_bus=None):
        assert event_bus is None
        observed.append(settings.smtp_host)
        if len(observed) >= 2:
            raise asyncio.CancelledError

    async def fake_acquire(engine):
        return object()

    async def fake_release(connection):
        return None

    monkeypatch.setattr("app.scheduler.reload_effective_settings", fake_reload)
    monkeypatch.setattr("app.scheduler.leadership_held", fake_held)
    monkeypatch.setattr("app.scheduler.run_scheduler_tick", fake_tick)
    monkeypatch.setattr("app.scheduler.acquire_leadership", fake_acquire)
    monkeypatch.setattr("app.scheduler.release_leadership", fake_release)
    with pytest.raises(asyncio.CancelledError):
        await scheduler_loop(db_engine, session_factory, Settings(), SchedulerState())
    # One reload before leadership plus one per inner tick: the changing host
    # proves the snapshot is refreshed while the advisory lock is held.
    assert observed == ["host-2", "host-3"]


async def test_advisory_lock_has_one_leader(db_engine) -> None:
    first = await acquire_leadership(db_engine)
    assert first is not None
    try:
        assert await acquire_leadership(db_engine) is None
    finally:
        await release_leadership(first)
    second = await acquire_leadership(db_engine)
    assert second is not None
    await release_leadership(second)


# --- leadership connection hygiene (M1) --------------------------------------


async def test_leadership_connection_is_idle_without_a_snapshot(db_engine) -> None:
    leader = await acquire_leadership(db_engine)
    assert leader is not None
    try:
        pid = await leader.scalar(text("SELECT pg_backend_pid()"))
        await leader.commit()
        async with db_engine.connect() as probe:
            row = (
                await probe.execute(
                    text("SELECT state, backend_xmin FROM pg_stat_activity WHERE pid = :pid"),
                    {"pid": pid},
                )
            ).one()
            await probe.rollback()
        assert row.state == "idle", row.state
        assert row.backend_xmin is None
        # A session advisory lock survives commit: another process still loses.
        assert await acquire_leadership(db_engine) is None
    finally:
        await release_leadership(leader)


async def test_leadership_probe_detects_a_lost_lock(db_engine) -> None:
    leader = await acquire_leadership(db_engine)
    assert leader is not None
    pid = await leader.scalar(text("SELECT pg_backend_pid()"))
    await leader.commit()
    try:
        assert await leadership_held(leader) is True
        async with db_engine.connect() as killer:
            await killer.execute(text("SELECT pg_terminate_backend(:pid)"), {"pid": pid})
            await killer.commit()
        assert await leadership_held(leader) is False
    finally:
        await release_leadership(leader)
    replacement = await acquire_leadership(db_engine)
    assert replacement is not None
    await release_leadership(replacement)


# --- reminder scan progress (M2) ---------------------------------------------


async def test_scan_progresses_past_already_reminded_tasks(authed_client, db_session) -> None:
    env = await _env(db_session)
    yesterday = NOW.date() - timedelta(days=1)
    async with authed_client(env["owner"]) as client:
        for index in range(5):
            await _create_task(
                client,
                env["project"],
                title=f"Overdue {index}",
                due_date=yesterday.isoformat(),
            )
    total = 0
    for _ in range(10):
        inserted = await scan_due_reminders(db_session, Settings(), now=NOW, limit=2)
        total += inserted
        if inserted == 0:
            break
    assert total == 5
    keys = list((await db_session.scalars(select(SchedulerJob.idempotency_key))).all())
    assert len(keys) == len(set(keys)) == 5


# --- bulk completion materialisation (M3) ------------------------------------


async def test_bulk_category_completion_materialises_one_successor(
    authed_client, db_session
) -> None:
    env = await _env(db_session)
    due = utcnow().date() + timedelta(days=1)
    async with authed_client(env["owner"]) as client:
        source = await _create_task(
            client,
            env["project"],
            title="Bulk recurring",
            status_id=env["doing"].id,
            due_date=due.isoformat(),
            recurrence={"freq": "daily", "timezone": "UTC"},
        )
        blocked = await _create_task(client, env["project"], title="Blocked by recurring")
        link = await client.post(
            f"/api/v1/tasks/{source['id']}/relations",
            json={"related_task_id": blocked["id"], "relation": "blocks"},
        )
        assert link.status_code == 201, link.text
        changed = await client.patch(
            f"/api/v1/projects/{env['project'].id}/statuses/{env['doing'].id}",
            json={"category": "done"},
        )
        assert changed.status_code == 200, changed.text
        activity = (await client.get(f"/api/v1/tasks/{blocked['id']}/activity")).json()["items"]
        assert [entry["verb"] for entry in activity].count("task.unblocked") == 1
        # Toggling the same category again is a no-op, not a second successor.
        again = await client.patch(
            f"/api/v1/projects/{env['project'].id}/statuses/{env['doing'].id}",
            json={"category": "done"},
        )
        assert again.status_code == 200

    tasks = await _tasks(db_session, env["project"])
    # source + blocked task + exactly one successor
    assert len(tasks) == 3
    successor = next(task for task in tasks if task.id not in (source["id"], blocked["id"]))
    assert successor.due_date == due + timedelta(days=1)
    rule = await db_session.scalar(
        select(TaskRecurrence)
        .where(TaskRecurrence.task_id == successor.id)
        .execution_options(populate_existing=True)
    )
    assert rule is not None
    occurrences = list(
        (
            await db_session.scalars(
                select(TaskRecurrenceOccurrence).execution_options(populate_existing=True)
            )
        ).all()
    )
    assert len(occurrences) == 1


async def test_completion_unblocks_dependents_and_successor_keeps_milestone(
    authed_client, db_session
) -> None:
    env = await _env(db_session, name="DepSched")
    due = utcnow().date() + timedelta(days=2)
    async with authed_client(env["owner"]) as client:
        blocker = await _create_task(
            client,
            env["project"],
            title="Recurring blocker",
            due_date=due.isoformat(),
            is_milestone=True,
            recurrence={"freq": "daily", "timezone": "UTC"},
        )
        blocked = await _create_task(client, env["project"], title="Blocked")
        link = await client.post(
            f"/api/v1/tasks/{blocker['id']}/relations",
            json={"related_task_id": blocked["id"], "relation": "blocks"},
        )
        assert link.status_code == 201, link.text
        await _patch(client, blocker, status_id=env["done"].id)
        activity = (await client.get(f"/api/v1/tasks/{blocked['id']}/activity")).json()["items"]
        assert [entry["verb"] for entry in activity].count("task.unblocked") == 1

    tasks = await _tasks(db_session, env["project"])
    successor = next(task for task in tasks if task.id not in (blocker["id"], blocked["id"]))
    assert successor.due_date == due + timedelta(days=1)
    assert successor.is_milestone is True


async def test_clearing_reminder_lead_to_null(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        task = await _create_task(client, env["project"], reminder_lead_minutes=60)
        cleared = await _patch(client, task, reminder_lead_minutes=None)
        assert cleared["reminder_lead_minutes"] is None
        disabled = await _patch(client, cleared, reminder_lead_minutes=0)
        assert disabled["reminder_lead_minutes"] == 0


# --- lifecycle edges ----------------------------------------------------------


async def test_concurrent_completion_creates_exactly_one_successor(
    authed_client, db_session
) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        task = await _create_task(
            client,
            env["project"],
            due_date=(utcnow().date() + timedelta(days=1)).isoformat(),
            recurrence={"freq": "daily", "timezone": "UTC"},
        )

        async def complete():
            return await client.patch(
                f"/api/v1/tasks/{task['id']}",
                json={"status_id": env["done"].id, "version": task["version"]},
            )

        first, second = await asyncio.gather(complete(), complete())
    assert sorted([first.status_code, second.status_code]) == [200, 409]
    assert len(await _tasks(db_session, env["project"])) == 2


async def test_move_completion_materialises_recurrence(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        task = await _create_task(
            client,
            env["project"],
            due_date=(utcnow().date() + timedelta(days=1)).isoformat(),
            recurrence={"freq": "weekly", "timezone": "UTC"},
        )
        moved = await client.post(
            f"/api/v1/tasks/{task['id']}/move",
            json={"status_id": env["done"].id, "version": task["version"]},
        )
        assert moved.status_code == 200, moved.text
    tasks = await _tasks(db_session, env["project"])
    assert len(tasks) == 2
    successor = next(row for row in tasks if row.id != task["id"])
    assert successor.due_date == date.fromisoformat(task["due_date"]) + timedelta(days=7)


async def test_stale_running_job_is_reclaimed_and_backoff_is_bounded(db_session) -> None:
    job = SchedulerJob(
        kind="task.reminder",
        status="running",
        run_at=NOW,
        payload={},
        attempts=1,
        max_attempts=3,
        locked_at=NOW - timedelta(minutes=10),
        locked_by="dead-worker",
    )
    db_session.add(job)
    await db_session.commit()
    assert await reclaim_stale_jobs(db_session, now=NOW) == 1
    refreshed = await db_session.scalar(
        select(SchedulerJob)
        .where(SchedulerJob.id == job.id)
        .execution_options(populate_existing=True)
    )
    assert refreshed is not None
    assert refreshed.status == "pending"
    assert refreshed.attempts == 2
    assert refreshed.locked_at is None and refreshed.locked_by is None
    assert _backoff(1) == timedelta(seconds=5)
    assert _backoff(2) == timedelta(seconds=10)
    assert _backoff(50) == timedelta(seconds=300)


async def test_retention_purges_only_succeeded_scheduler_jobs(db_session) -> None:
    from app.retention import purge_finished_scheduler_jobs

    old = NOW - timedelta(days=100)
    succeeded = SchedulerJob(
        kind="task.reminder",
        status="succeeded",
        run_at=old,
        payload={},
        attempts=1,
        max_attempts=5,
        finished_at=old,
    )
    dead = SchedulerJob(
        kind="task.reminder",
        status="dead_letter",
        run_at=old,
        payload={},
        attempts=5,
        max_attempts=5,
        finished_at=old,
    )
    fresh = SchedulerJob(
        kind="task.reminder",
        status="succeeded",
        run_at=NOW,
        payload={},
        attempts=1,
        max_attempts=5,
        finished_at=NOW,
    )
    db_session.add_all([succeeded, dead, fresh])
    await db_session.commit()
    deleted = await purge_finished_scheduler_jobs(
        db_session, now=NOW, retention_days=90, batch_size=10, max_per_run=10
    )
    assert deleted == 1
    remaining = set(
        (await db_session.scalars(select(SchedulerJob.id).order_by(SchedulerJob.id))).all()
    )
    assert remaining == {dead.id, fresh.id}
