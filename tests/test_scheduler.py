"""Scheduler, recurrence and reminder contracts against real PostgreSQL.

Covers the E09 acceptance surface: recurring task generation exactly once
(including reopen/re-complete), timezone-aware next dates, UNTIL
deactivation, idempotent reminder jobs feeding the existing inbox,
retry/dead-letter accounting, advisory-lock leadership and the instance-admin
visibility endpoints with the usual 404/403 gates.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import select

from app.config import Settings
from app.models import (
    ActivityEvent,
    SchedulerJob,
    Task,
    TaskRecurrence,
    TaskReminder,
    utcnow,
)
from app.scheduler import (
    acquire_leadership,
    release_leadership,
    run_one_job,
    run_scheduler_tick,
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


async def test_completion_uses_late_date_and_until_deactivates(authed_client, db_session) -> None:
    env = await _env(db_session)
    today = utcnow().date()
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
