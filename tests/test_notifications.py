"""Notification preferences, mutes, unsubscribe, inbox filters and fan-out.

Email delivery itself is covered in test_email_delivery.py; here the
assertions stop at the durable outbox row (recipient, template, provenance)
so the event -> notification -> email pipeline is tested without a live
SMTP server.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text

from app.config import Settings
from app.models import (
    ActivityEvent,
    EmailActionToken,
    EmailOutbox,
    InboxRead,
    Notification,
    NotificationMute,
    NotificationPreference,
    NotificationUnsubscribeToken,
    SchedulerJob,
    User,
    utcnow,
)
from app.scheduler import run_scheduler_tick
from app.services.email import enqueue_email, handle_email_job
from app.services.notification_delivery import (
    handle_digest_job,
    scan_immediate_notifications,
    scan_notification_digests,
)
from app.services.notification_preferences import (
    consume_unsubscribe_token,
    issue_unsubscribe_token,
)
from tests.api_helpers import (
    add_project_member,
    add_workspace_member,
    create_seeded_project,
    create_user,
    create_workspace,
)
from tests.fake_smtp import FakeSmtp, fake_smtp_server
from tests.fake_smtp import smtp_settings as fake_smtp_settings

NOW = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)


@pytest.fixture()
def fake_smtp() -> Iterator[FakeSmtp]:
    with fake_smtp_server() as server:
        yield server


def email_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "email_enabled": True,
        "smtp_host": "127.0.0.1",
        "smtp_port": 1,
        "smtp_security": "none",
        "smtp_from_address": "dispatch@example.test",
        "public_base_url": "http://dispatch.example.test",
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


def _doc(text: str) -> dict[str, object]:
    return {
        "root": {
            "type": "root",
            "children": [{"type": "paragraph", "children": [{"type": "text", "text": text}]}],
        }
    }


async def _env(db_session, *, name: str = "Notify"):
    owner = await create_user(db_session, f"owner-{name.lower()}")
    owner.email = f"owner-{name.lower()}@example.test"
    member = await create_user(db_session, f"member-{name.lower()}")
    member.email = f"member-{name.lower()}@example.test"
    outsider = await create_user(db_session, f"outsider-{name.lower()}")
    outsider.email = f"outsider-{name.lower()}@example.test"
    admin = await create_user(db_session, f"admin-{name.lower()}", is_instance_admin=True)
    workspace = await create_workspace(db_session, name=name)
    for user, role in ((owner, "owner"), (member, "member")):
        await add_workspace_member(db_session, workspace, user, role)
    project, _board, todo, doing, done = await create_seeded_project(
        db_session, workspace, name=f"{name} Project", key_prefix="NTF"
    )
    for user, role in ((owner, "owner"), (member, "member")):
        await add_project_member(db_session, project, user, role)
    await db_session.commit()
    return {
        "owner": owner,
        "member": member,
        "outsider": outsider,
        "admin": admin,
        "workspace": workspace,
        "project": project,
        "todo": todo,
        "doing": doing,
        "done": done,
    }


async def _create_task(client, project, **fields):
    response = await client.post(
        f"/api/v1/projects/{project.id}/tasks", json={"title": "Task", **fields}
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _preference(db_session, user, cadence: str = "immediate", **values):
    row = NotificationPreference(user_id=user.id, digest_cadence=cadence, **values)
    db_session.add(row)
    await db_session.commit()
    return row


# -- preferences API ---------------------------------------------------------


async def test_preferences_defaults_update_and_conflict(authed_client, db_session) -> None:
    env = await _env(db_session, name="Prefs")
    async with authed_client(env["owner"]) as client:
        read = await client.get("/api/v1/notification-preferences")
        assert read.status_code == 200, read.text
        body = read.json()
        assert body == {
            "in_app_enabled": True,
            "email_enabled": True,
            "push_enabled": True,
            "digest_cadence": "daily",
            "digest_hour": 8,
            "timezone": "UTC",
            "version": 1,
        }
        updated = await client.put(
            "/api/v1/notification-preferences",
            json={
                "expected_version": 1,
                "digest_cadence": "weekly",
                "digest_hour": 18,
                "timezone": "Europe/Berlin",
                "email_enabled": False,
            },
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["version"] == 2
        assert updated.json()["digest_cadence"] == "weekly"
        stale = await client.put(
            "/api/v1/notification-preferences",
            json={"expected_version": 1, "digest_hour": 9},
        )
        assert stale.status_code == 409, stale.text
        assert stale.json()["code"] == "preference_conflict"
        invalid = await client.put(
            "/api/v1/notification-preferences",
            json={"expected_version": 2, "timezone": "Not/AZone"},
        )
        assert invalid.status_code == 422, invalid.text


async def test_preferences_are_private_to_the_caller(authed_client, db_session) -> None:
    env = await _env(db_session, name="Private")
    await _preference(db_session, env["member"], cadence="off")
    async with authed_client(env["owner"]) as client:
        read = await client.get("/api/v1/notification-preferences")
    assert read.json()["digest_cadence"] == "daily"


# -- mutes -------------------------------------------------------------------


async def test_mutes_create_list_delete_and_authz(authed_client, db_session) -> None:
    env = await _env(db_session, name="Mutes")
    other_workspace = await create_workspace(db_session, name="Hidden")
    hidden_project, *_ = await create_seeded_project(
        db_session, other_workspace, name="Hidden Project", key_prefix="HID"
    )
    async with authed_client(env["owner"]) as client:
        created = await client.post(
            "/api/v1/notification-mutes", json={"project_id": env["project"].id}
        )
        assert created.status_code == 201, created.text
        assert created.json()["project_name"] == "Mutes Project"
        mute_id = created.json()["id"]
        listed = await client.get("/api/v1/notification-mutes")
        assert [row["id"] for row in listed.json()["items"]] == [mute_id]
        duplicate = await client.post(
            "/api/v1/notification-mutes", json={"project_id": env["project"].id}
        )
        assert duplicate.status_code == 201
        assert duplicate.json()["id"] == mute_id
        both = await client.post(
            "/api/v1/notification-mutes",
            json={"project_id": env["project"].id, "task_id": 1},
        )
        assert both.status_code == 422
        hidden = await client.post(
            "/api/v1/notification-mutes", json={"project_id": hidden_project.id}
        )
        assert hidden.status_code == 404, hidden.text
    # Another user cannot delete or see the mute.
    async with authed_client(env["member"]) as client:
        denied = await client.delete(f"/api/v1/notification-mutes/{mute_id}")
        assert denied.status_code == 404, denied.text
        empty = await client.get("/api/v1/notification-mutes")
        assert empty.json()["items"] == []
    async with authed_client(env["owner"]) as client:
        removed = await client.delete(f"/api/v1/notification-mutes/{mute_id}")
        assert removed.status_code == 204
        again = await client.delete(f"/api/v1/notification-mutes/{mute_id}")
        assert again.status_code == 404


async def test_task_mute_requires_a_visible_task(authed_client, db_session) -> None:
    env = await _env(db_session, name="TaskMute")
    async with authed_client(env["owner"]) as client:
        task = await _create_task(client, env["project"])
        created = await client.post("/api/v1/notification-mutes", json={"task_id": task["id"]})
        assert created.status_code == 201, created.text
        assert created.json()["task_key"] == f"NTF-{task['task_number']}"
    async with authed_client(env["outsider"]) as client:
        hidden = await client.post("/api/v1/notification-mutes", json={"task_id": task["id"]})
        assert hidden.status_code == 404


# -- unsubscribe -------------------------------------------------------------


async def test_unsubscribe_token_disables_optional_email(authed_client, db_session) -> None:
    env = await _env(db_session, name="Unsub")
    async with authed_client(env["owner"]) as client:
        minted = await client.post("/api/v1/notification-unsubscribe-token")
        assert minted.status_code == 200, minted.text
        token = minted.json()["token"]
        assert token.startswith("dnu_")
        # Only the hash is persisted.
        stored = (await db_session.scalars(select(NotificationUnsubscribeToken))).all()
        assert stored and all(token not in row.token_hash for row in stored)
        unknown = await client.post(
            "/api/v1/notifications/unsubscribe", json={"token": "dnu_not-a-token"}
        )
        assert unknown.json() == {"unsubscribed": False}
        done = await client.post("/api/v1/notifications/unsubscribe", json={"token": token})
        assert done.json() == {"unsubscribed": True}
        prefs = await client.get("/api/v1/notification-preferences")
        assert prefs.json()["email_enabled"] is False
        assert prefs.json()["digest_cadence"] == "off"
        again = await client.post("/api/v1/notifications/unsubscribe", json={"token": token})
        assert again.json() == {"unsubscribed": True}


# -- inbox filters and badge -------------------------------------------------


async def _seed_activity(db_session, env, task, actor):
    rows = []
    for verb, changes in (
        ("comment.added", {"comment_id": 1}),
        ("comment.mentioned", {"mentioned_user_ids": [env["owner"].id]}),
        ("task.due_soon", {"due_date": "2026-06-16"}),
        ("task.field_changed", {"assignee_id": [None, env["owner"].id]}),
    ):
        row = ActivityEvent(
            workspace_id=env["workspace"].id,
            project_id=env["project"].id,
            task_id=task["id"],
            actor_id=actor.id,
            verb=verb,
            changes=changes,
        )
        db_session.add(row)
        await db_session.flush()
        rows.append(row)
    await db_session.commit()
    return rows


async def test_inbox_filters_and_unread_badge(authed_client, db_session) -> None:
    env = await _env(db_session, name="Inbox")
    async with authed_client(env["owner"]) as client:
        task = await _create_task(client, env["project"])
    rows = await _seed_activity(db_session, env, task, env["member"])
    db_session.add(InboxRead(user_id=env["owner"].id, activity_id=rows[0].id))
    await db_session.commit()

    async with authed_client(env["owner"]) as client:
        everything = await client.get("/api/v1/inbox")
        assert len(everything.json()["items"]) == 4
        mentions = await client.get("/api/v1/inbox?type=mention")
        assert [item["verb"] for item in mentions.json()["items"]] == ["comment.mentioned"]
        reminders = await client.get("/api/v1/inbox?type=reminder")
        assert [item["verb"] for item in reminders.json()["items"]] == ["task.due_soon"]
        assignments = await client.get("/api/v1/inbox?type=assignment")
        assert [item["verb"] for item in assignments.json()["items"]] == ["task.field_changed"]
        unread = await client.get("/api/v1/inbox/unread-count")
        assert unread.json() == {"unread": 3}
        by_project = await client.get(f"/api/v1/inbox?project_id={env['project'].id}")
        assert len(by_project.json()["items"]) == 4
        by_task = await client.get(f"/api/v1/inbox?task_id={task['id']}&unread_only=true")
        assert len(by_task.json()["items"]) == 3
        invalid = await client.get("/api/v1/inbox?type=nope")
        assert invalid.status_code == 422

        # Mutating the inbox's badge: mark all read -> zero.
        marked = await client.post("/api/v1/inbox/read-all")
        assert marked.json()["marked"] == 3
        assert (await client.get("/api/v1/inbox/unread-count")).json() == {"unread": 0}


async def test_mute_hides_inbox_entries_and_in_app_switch_empties_it(
    authed_client, db_session
) -> None:
    env = await _env(db_session, name="InboxMute")
    async with authed_client(env["owner"]) as client:
        task = await _create_task(client, env["project"])
    await _seed_activity(db_session, env, task, env["member"])
    async with authed_client(env["owner"]) as client:
        assert len((await client.get("/api/v1/inbox")).json()["items"]) == 4
        mute = await client.post(
            "/api/v1/notification-mutes", json={"project_id": env["project"].id}
        )
        assert mute.status_code == 201
        assert (await client.get("/api/v1/inbox")).json()["items"] == []
        assert (await client.get("/api/v1/inbox/unread-count")).json() == {"unread": 0}
        await client.delete(f"/api/v1/notification-mutes/{mute.json()['id']}")
        assert len((await client.get("/api/v1/inbox")).json()["items"]) == 4

        prefs = await client.get("/api/v1/notification-preferences")
        disabled = await client.put(
            "/api/v1/notification-preferences",
            json={"expected_version": prefs.json()["version"], "in_app_enabled": False},
        )
        assert disabled.status_code == 200
        assert (await client.get("/api/v1/inbox")).json()["items"] == []


# -- event fan-out -----------------------------------------------------------


async def _notifications(db_session, user) -> list[Notification]:
    return list(
        (
            await db_session.scalars(
                select(Notification)
                .where(Notification.user_id == user.id)
                .order_by(Notification.id)
                .execution_options(populate_existing=True)
            )
        ).all()
    )


async def _queue_test_email(db_session, user, key: str) -> EmailOutbox:
    from app.services.email_templates import render_email

    row = await enqueue_email(
        db_session,
        to_address=user.email or "",
        rendered=render_email("test_email", {}),
        user_id=user.id,
        idempotency_key=key,
    )
    await db_session.commit()
    assert row is not None
    return row


async def _outbox(db_session) -> list[EmailOutbox]:
    return list(
        (
            await db_session.scalars(
                select(EmailOutbox)
                .order_by(EmailOutbox.id)
                .execution_options(populate_existing=True)
            )
        ).all()
    )


async def test_assignment_creates_notification_and_immediate_email(
    authed_client, db_session
) -> None:
    env = await _env(db_session, name="Assign")
    await _preference(db_session, env["member"], cadence="immediate")
    async with authed_client(env["owner"]) as client:
        task = await _create_task(client, env["project"], assignee_id=env["member"].id)
    rows = await _notifications(db_session, env["member"])
    assert [row.type for row in rows] == ["assignment"]
    assert rows[0].task_id == task["id"]

    scan_now = utcnow() + timedelta(minutes=2)
    scanned = await scan_immediate_notifications(db_session, email_settings(), now=scan_now)
    assert scanned == 1
    outbox = await _outbox(db_session)
    assert len(outbox) == 1
    assert outbox[0].template_key == "assignment"
    assert outbox[0].to_address == env["member"].email
    assert "NTF-" in outbox[0].subject
    assert "unsubscribe#token=" in outbox[0].body_text
    assert (await _notifications(db_session, env["member"]))[0].emailed_at is not None
    # A second scan cannot double-send.
    assert await scan_immediate_notifications(db_session, email_settings(), now=scan_now) == 0


async def test_reassignment_and_self_assignment(authed_client, db_session) -> None:
    env = await _env(db_session, name="Reassign")
    async with authed_client(env["owner"]) as client:
        task = await _create_task(client, env["project"])
        patched = await client.patch(
            f"/api/v1/tasks/{task['id']}",
            json={"assignee_id": env["member"].id, "version": task["version"]},
        )
        assert patched.status_code == 200, patched.text
        # Assigning to yourself creates no notification.
        version = patched.json()["version"]
        self_assigned = await client.patch(
            f"/api/v1/tasks/{task['id']}",
            json={"assignee_id": env["owner"].id, "version": version},
        )
        assert self_assigned.status_code == 200
    member_rows = await _notifications(db_session, env["member"])
    owner_rows = await _notifications(db_session, env["owner"])
    assert [row.type for row in member_rows] == ["assignment"]
    assert owner_rows == []


async def test_co_assignee_add_notifies_and_receives_comment(authed_client, db_session) -> None:
    """E17 reconciliation: co-assignees are notified and are recipients."""
    env = await _env(db_session, name="CoAssign")
    async with authed_client(env["owner"]) as client:
        task = await _create_task(client, env["project"])
        added = await client.put(f"/api/v1/tasks/{task['id']}/assignees/{env['member'].id}")
        assert added.status_code == 204, added.text
        comment = await client.post(
            f"/api/v1/tasks/{task['id']}/comments",
            json={"body_json": _doc("ping")},
        )
        assert comment.status_code == 201, comment.text
    rows = await _notifications(db_session, env["member"])
    assert [row.type for row in rows] == ["assignment", "comment"]


async def test_bulk_update_notifies_new_assignees(authed_client, db_session) -> None:
    """EAB-84 reconciliation: a bulk assignee change notifies too."""
    env = await _env(db_session, name="BulkAssign")
    async with authed_client(env["owner"]) as client:
        task = await _create_task(client, env["project"])
        result = await client.post(
            f"/api/v1/projects/{env['project'].id}/tasks/bulk",
            json={
                "operation": "update",
                "items": [{"task_id": task["id"], "fields": {"assignees": [env["member"].id]}}],
            },
        )
        assert result.status_code == 200, result.text
        assert result.json()["succeeded"] == 1
    rows = await _notifications(db_session, env["member"])
    assert [row.type for row in rows] == ["assignment"]


async def test_mention_and_comment_notifications(authed_client, db_session) -> None:
    env = await _env(db_session, name="Comment")
    await _preference(db_session, env["member"], cadence="immediate")
    await _preference(db_session, env["owner"], cadence="immediate")
    async with authed_client(env["owner"]) as client:
        task = await _create_task(client, env["project"], assignee_id=env["member"].id)
        comment = await client.post(
            f"/api/v1/tasks/{task['id']}/comments",
            json={"body_json": _doc(f"@{env['member'].username} please check")},
        )
        assert comment.status_code == 201, comment.text
    member_rows = await _notifications(db_session, env["member"])
    types = [row.type for row in member_rows]
    assert "mention" in types
    # The mentioned assignee is not also spammed with the generic comment.
    assert types.count("comment") == 0
    owner_rows = await _notifications(db_session, env["owner"])
    assert owner_rows == []  # actor never notifies themselves


async def test_comment_notifies_watcher_without_mention(authed_client, db_session) -> None:
    env = await _env(db_session, name="Watch")
    async with authed_client(env["owner"]) as client:
        task = await _create_task(client, env["project"])
        await client.put(f"/api/v1/tasks/{task['id']}/watchers/{env['member'].id}")
        comment = await client.post(
            f"/api/v1/tasks/{task['id']}/comments",
            json={"body_json": _doc("hi")},
        )
        assert comment.status_code == 201, comment.text
    rows = await _notifications(db_session, env["member"])
    assert [row.type for row in rows] == ["comment"]


async def test_reminder_creates_notification_for_assignee(
    authed_client, db_session, session_factory
) -> None:
    env = await _env(db_session, name="Remind")
    await _preference(db_session, env["member"], cadence="immediate")
    tomorrow = NOW.date() + timedelta(days=1)
    async with authed_client(env["owner"]) as client:
        await _create_task(
            client,
            env["project"],
            due_date=tomorrow.isoformat(),
            assignee_id=env["member"].id,
        )
    result = await run_scheduler_tick(session_factory, email_settings(), now=NOW)
    assert result.reminders_enqueued == 1
    rows = await _notifications(db_session, env["member"])
    assert [row.type for row in rows] == ["assignment", "due_soon"]
    assert rows[-1].activity_id is not None


# -- digests -----------------------------------------------------------------


async def test_digest_job_is_idempotent(authed_client, db_session) -> None:
    env = await _env(db_session, name="Digest")
    await _preference(db_session, env["member"], cadence="daily", digest_hour=0)
    async with authed_client(env["owner"]) as client:
        await _create_task(client, env["project"], assignee_id=env["member"].id)
    created_at = await db_session.scalar(
        select(Notification.created_at).where(Notification.user_id == env["member"].id)
    )
    assert created_at is not None
    later = datetime.now(UTC) + timedelta(hours=1)
    assert await scan_notification_digests(db_session, email_settings(), now=later) == 1
    assert await scan_notification_digests(db_session, email_settings(), now=later) == 0
    job = await db_session.scalar(
        select(SchedulerJob).where(SchedulerJob.kind == "notification.digest")
    )
    assert job is not None
    await handle_digest_job(db_session, job, email_settings(), now=later)
    await db_session.commit()
    outbox = await _outbox(db_session)
    assert [row.template_key for row in outbox] == ["digest"]
    assert "NTF-" in outbox[0].body_text
    notifications = await _notifications(db_session, env["member"])
    assert all(row.emailed_at is not None for row in notifications)
    # Replaying the job sends no second digest.
    await handle_digest_job(db_session, job, email_settings(), now=later)
    await db_session.commit()
    assert len(await _outbox(db_session)) == 1


async def test_off_cadence_and_mutes_suppress_email(authed_client, db_session) -> None:
    env = await _env(db_session, name="Suppress")
    preference = await _preference(db_session, env["member"], cadence="off")
    async with authed_client(env["owner"]) as client:
        await _create_task(client, env["project"], assignee_id=env["member"].id)
    assert await scan_immediate_notifications(db_session, email_settings()) == 0
    assert await _outbox(db_session) == []

    # Mutes suppress too, even with an immediate cadence.
    preference.digest_cadence = "immediate"
    db_session.add(NotificationMute(user_id=env["member"].id, project_id=env["project"].id))
    await db_session.commit()
    assert await scan_immediate_notifications(db_session, email_settings()) == 0
    assert await _outbox(db_session) == []


# -- review follow-ups -------------------------------------------------------


async def test_digest_scan_covers_users_past_the_scan_limit(db_session) -> None:
    """H-1: the limit applies to eligible users, not the first N user ids."""
    users: list[User] = []
    for index in range(51):
        user = User(
            username=f"digest-user-{index}",
            display_name=f"Digest User {index}",
            email=f"digest-{index}@example.test",
        )
        db_session.add(user)
        await db_session.flush()
        db_session.add(
            NotificationPreference(user_id=user.id, digest_cadence="daily", digest_hour=0)
        )
        db_session.add(Notification(user_id=user.id, type="comment", title=f"Item {index}"))
        users.append(user)
    await db_session.commit()
    moment = datetime.now(UTC) + timedelta(hours=1)
    assert await scan_notification_digests(db_session, email_settings(), now=moment) == 50
    assert await scan_notification_digests(db_session, email_settings(), now=moment) == 1
    assert await scan_notification_digests(db_session, email_settings(), now=moment) == 0
    jobs = (
        await db_session.scalars(
            select(SchedulerJob).where(SchedulerJob.kind == "notification.digest")
        )
    ).all()
    assert {job.payload["user_id"] for job in jobs} == {user.id for user in users}


async def test_removed_member_loses_notifications_and_queued_mail(
    authed_client, db_session, fake_smtp
) -> None:
    """M-1: membership removal stops fan-out and suppresses queued email."""
    env = await _env(db_session, name="Removed")
    await _preference(db_session, env["member"], cadence="immediate")
    async with authed_client(env["owner"]) as client:
        task = await _create_task(client, env["project"])
        watching = await client.put(f"/api/v1/tasks/{task['id']}/watchers/{env['member'].id}")
        assert watching.status_code == 204, watching.text
        comment = await client.post(
            f"/api/v1/tasks/{task['id']}/comments",
            json={"body_json": _doc("first note")},
        )
        assert comment.status_code == 201, comment.text
    assert [row.type for row in await _notifications(db_session, env["member"])] == ["comment"]
    # Past the scan's settle delay without moving the outbox clock forward.
    await db_session.execute(
        text("UPDATE notification SET created_at = now() - interval '5 minutes'")
    )
    await db_session.commit()
    settings = fake_smtp_settings(fake_smtp.port)
    assert await scan_immediate_notifications(db_session, settings) == 1
    outbox_row = (await _outbox(db_session))[0]

    async with authed_client(env["owner"]) as client:
        removed = await client.delete(
            f"/api/v1/projects/{env['project'].id}/members/{env['member'].id}"
        )
        assert removed.status_code == 204, removed.text
        second = await client.post(
            f"/api/v1/tasks/{task['id']}/comments",
            json={"body_json": _doc("after removal")},
        )
        assert second.status_code == 201, second.text
    # No new row for the removed member (the first stays as history).
    assert len(await _notifications(db_session, env["member"])) == 1
    await handle_email_job(
        db_session,
        SchedulerJob(kind="email.send", payload={"outbox_id": outbox_row.id}),
        settings,
    )
    await db_session.refresh(outbox_row)
    assert outbox_row.status == "cancelled"
    assert fake_smtp.messages == []


async def test_edited_comment_mention_notifies(authed_client, db_session) -> None:
    """L-1: a mention added by editing behaves like a new mention."""
    env = await _env(db_session, name="Edited")
    async with authed_client(env["owner"]) as client:
        task = await _create_task(client, env["project"])
        created = await client.post(
            f"/api/v1/tasks/{task['id']}/comments",
            json={"body_json": _doc("no mention yet")},
        )
        assert created.status_code == 201, created.text
        edited = await client.patch(
            f"/api/v1/comments/{created.json()['id']}",
            json={"body_json": _doc(f"now ping @{env['member'].username}")},
        )
        assert edited.status_code == 200, edited.text
    rows = await _notifications(db_session, env["member"])
    assert [row.type for row in rows] == ["mention"]
    assert rows[0].activity_id is not None


async def test_unsubscribe_suppresses_queued_email(authed_client, db_session, fake_smtp) -> None:
    """L-2: delivery-time re-check, not just enqueue-time suppression."""
    env = await _env(db_session, name="Queued")
    await _preference(db_session, env["member"], cadence="immediate")
    async with authed_client(env["owner"]) as client:
        await _create_task(client, env["project"], assignee_id=env["member"].id)
    await db_session.execute(
        text("UPDATE notification SET created_at = now() - interval '5 minutes'")
    )
    await db_session.commit()
    settings = fake_smtp_settings(fake_smtp.port)
    assert await scan_immediate_notifications(db_session, settings) == 1
    outbox_row = (await _outbox(db_session))[0]

    token = await issue_unsubscribe_token(db_session, env["member"].id)
    await db_session.commit()
    assert await consume_unsubscribe_token(db_session, token) is not None

    await handle_email_job(
        db_session,
        SchedulerJob(kind="email.send", payload={"outbox_id": outbox_row.id}),
        settings,
    )
    await db_session.refresh(outbox_row)
    assert outbox_row.status == "cancelled"
    assert fake_smtp.messages == []


async def test_mark_all_read_respects_inbox_filters(authed_client, db_session) -> None:
    """L-3: filtered mark-all must not clear the rest of the inbox."""
    env = await _env(db_session, name="ReadAll")
    async with authed_client(env["owner"]) as client:
        task = await _create_task(client, env["project"])
    await _seed_activity(db_session, env, task, env["member"])
    async with authed_client(env["owner"]) as client:
        marked = await client.post("/api/v1/inbox/read-all?type=mention")
        assert marked.status_code == 200, marked.text
        assert marked.json()["marked"] == 1
        assert (await client.get("/api/v1/inbox/unread-count")).json() == {"unread": 3}
        all_marked = await client.post("/api/v1/inbox/read-all")
        assert all_marked.json()["marked"] == 3


async def test_malformed_stored_email_keeps_generic_reset_and_rejects_invite(
    authed_client, db_session, app
) -> None:
    """L-7: a bad stored address is never a 500 (and no enumeration)."""
    env = await _env(db_session, name="BadMail")
    broken = User(username="broken-mail", display_name="Broken", email="not-an-email")
    db_session.add(broken)
    await db_session.commit()
    previous = await _enable_email(app)
    try:
        async with authed_client(env["owner"]) as client:
            requested = await client.post(
                "/api/v1/auth/password-reset/request",
                json={"username_or_email": "not-an-email"},
            )
            assert requested.status_code == 202
            assert requested.json() == {"status": "accepted"}
        async with authed_client(env["admin"]) as client:
            invitation = await client.post(f"/api/v1/admin/users/{broken.id}/invitation")
            assert invitation.status_code == 422, invitation.text
    finally:
        app.state.settings = previous


async def test_retention_purges_notification_email_history(db_session, session_factory) -> None:
    """L-6: delivered notifications, outbox history and expired tokens sweep."""
    from app.retention import run_retention_sweep

    user = User(username="retention-mail", display_name="Retention")
    db_session.add(user)
    await db_session.flush()
    old = utcnow() - timedelta(days=200)
    db_session.add(
        Notification(
            user_id=user.id,
            type="comment",
            title="Old",
            created_at=old,
            updated_at=old,
        )
    )
    db_session.add(
        EmailOutbox(
            to_address="someone@example.test",
            subject="Old",
            body_text="old",
            template_key="test_email",
            template_version=1,
            status="sent",
            next_attempt_at=old,
            sent_at=old,
            created_at=old,
            updated_at=old,
        )
    )
    db_session.add(
        NotificationUnsubscribeToken(
            user_id=user.id, token_hash="a" * 64, expires_at=old, created_at=old, updated_at=old
        )
    )
    db_session.add(
        EmailActionToken(
            user_id=user.id,
            purpose="password_reset",
            token_hash="b" * 64,
            expires_at=old,
            created_at=old,
            updated_at=old,
        )
    )
    await db_session.commit()
    result = await run_retention_sweep(
        session_factory, retention_days=90, batch_size=10, max_per_run=100
    )
    assert result.notifications_deleted == 1
    assert result.email_outbox_deleted == 1
    assert result.email_tokens_deleted == 2


# -- admin email surface -----------------------------------------------------


async def test_admin_email_status_is_instance_admin_only(authed_client, db_session) -> None:
    env = await _env(db_session, name="Admin")
    async with authed_client(env["member"]) as client:
        denied = await client.get("/api/v1/admin/email/status")
        assert denied.status_code == 403, denied.text
        forbidden_test = await client.post("/api/v1/admin/email/test", json={})
        assert forbidden_test.status_code == 403
    async with authed_client(env["admin"]) as client:
        status = await client.get("/api/v1/admin/email/status")
        assert status.status_code == 200, status.text
        assert status.json()["configured"] is False
        outbox = await client.get("/api/v1/admin/email/outbox")
        assert outbox.status_code == 200
        assert outbox.json()["items"] == []
        not_configured = await client.post(
            "/api/v1/admin/email/test", json={"to_address": "admin@example.test"}
        )
        assert not_configured.status_code == 502, not_configured.text


async def test_smtp_password_is_write_only_and_never_in_settings_api(
    authed_client, db_session, app
) -> None:
    from pydantic import SecretStr

    env = await _env(db_session, name="Secrets")
    # The API needs a bootstrap key to encrypt a write-only secret.
    app.state.bootstrap_settings = app.state.bootstrap_settings.model_copy(
        update={"settings_key": SecretStr("k" * 32)}
    )
    async with authed_client(env["admin"]) as client:
        before = await client.get("/api/v1/settings")
        assert before.json()["values"]["smtp_password_configured"] is False
        assert "smtp_password" not in before.json()["values"]
        saved = await client.put(
            "/api/v1/settings",
            json={
                "expected_revision": before.json()["revision"],
                "values": {
                    "email_enabled": True,
                    "smtp_host": "smtp.example.test",
                    "smtp_password": "super-secret-smtp-password",
                },
            },
        )
        assert saved.status_code == 200, saved.text
        assert "super-secret-smtp-password" not in saved.text
        assert saved.json()["values"]["smtp_password_configured"] is True
        after = await client.get("/api/v1/settings")
        assert "super-secret-smtp-password" not in after.text
    ciphertext = (
        await db_session.execute(
            text("SELECT ciphertext FROM app_setting_secret WHERE key='smtp_password'")
        )
    ).scalar_one()
    assert "super-secret-smtp-password" not in ciphertext


# -- password reset / invitation --------------------------------------------


async def _enable_email(app, settings: Settings | None = None) -> Settings:
    previous = app.state.settings
    app.state.settings = settings or email_settings()
    return previous


def _token_from_body(body: str, path: str) -> str:
    # Fragment links (preferred) with a query fallback for older mail.
    match = re.search(rf"{re.escape(path)}[?#]token=([A-Za-z0-9_%.-]+)", body)
    assert match is not None, body
    return match.group(1)


async def test_password_reset_request_and_confirm(authed_client, db_session, app) -> None:
    env = await _env(db_session, name="Reset")
    previous = await _enable_email(app)
    try:
        async with authed_client(env["owner"]) as client:
            # Unknown account: same generic answer, no email row.
            unknown = await client.post(
                "/api/v1/auth/password-reset/request",
                json={"username_or_email": "nobody@example.test"},
            )
            assert unknown.status_code == 202
            assert unknown.json() == {"status": "accepted"}
            requested = await client.post(
                "/api/v1/auth/password-reset/request",
                json={"username_or_email": env["owner"].email},
            )
            assert requested.status_code == 202
    finally:
        app.state.settings = previous
    outbox = await _outbox(db_session)
    assert [row.template_key for row in outbox] == ["password_reset"]
    token = _token_from_body(outbox[0].body_text, "/reset-password")
    stored = (await db_session.scalars(select(EmailActionToken))).all()
    assert stored and all(token not in row.token_hash for row in stored)

    async with authed_client(env["owner"]) as client:
        weak = await client.post(
            "/api/v1/auth/password-reset/confirm",
            json={"token": token, "new_password": "short"},
        )
        assert weak.status_code == 422
        # A failed policy check leaves the link usable.
        done = await client.post(
            "/api/v1/auth/password-reset/confirm",
            json={"token": token, "new_password": "A-very-long-new-password-1"},
        )
        assert done.status_code == 200, done.text
        assert done.json() == {"status": "password_updated"}
        replay = await client.post(
            "/api/v1/auth/password-reset/confirm",
            json={"token": token, "new_password": "A-very-long-new-password-2"},
        )
        assert replay.status_code == 400
        assert replay.json()["code"] == "invalid_email_token"


async def test_invitation_requires_admin_and_passwordless_user(
    authed_client, db_session, app
) -> None:
    env = await _env(db_session, name="Invite")
    # Passwordless (SSO-style) account: the only safe invitation target.
    invited = User(
        username="invited-user",
        display_name="Invited User",
        email="invited@example.test",
    )
    db_session.add(invited)
    await db_session.commit()
    previous = await _enable_email(app)
    try:
        async with authed_client(env["member"]) as client:
            denied = await client.post(f"/api/v1/admin/users/{invited.id}/invitation")
            assert denied.status_code == 403
        async with authed_client(env["admin"]) as client:
            has_password = await client.post(f"/api/v1/admin/users/{env['owner'].id}/invitation")
            assert has_password.status_code == 409
            sent = await client.post(f"/api/v1/admin/users/{invited.id}/invitation")
            assert sent.status_code == 200, sent.text
            assert sent.json()["sent"] is True
    finally:
        app.state.settings = previous
    outbox = await _outbox(db_session)
    assert [row.template_key for row in outbox] == ["invitation"]
    token = _token_from_body(outbox[0].body_text, "/accept-invitation")
    async with authed_client(invited) as client:
        accepted = await client.post(
            "/api/v1/auth/invitation/accept",
            json={"token": token, "password": "Another-very-long-password-1"},
        )
        assert accepted.status_code == 200, accepted.text
        assert accepted.json() == {"status": "password_set"}
        replay = await client.post(
            "/api/v1/auth/invitation/accept",
            json={"token": token, "password": "Another-very-long-password-2"},
        )
        assert replay.status_code == 400


async def test_transactional_mail_bypasses_notification_opt_out(
    authed_client, db_session, app, fake_smtp
) -> None:
    """H-2: opted-out users still get password reset and invitation mail."""
    env = await _env(db_session, name="Transactional")
    invited = User(
        username="opted-out-invitee",
        display_name="Opted Out",
        email="opted-out-invitee@example.test",
    )
    db_session.add(invited)
    await db_session.commit()
    for user in (env["owner"], invited):
        await _preference(db_session, user, cadence="off", email_enabled=False)
    settings = fake_smtp_settings(fake_smtp.port)
    previous = await _enable_email(app, settings)
    try:
        async with authed_client(env["owner"]) as client:
            requested = await client.post(
                "/api/v1/auth/password-reset/request",
                json={"username_or_email": env["owner"].email},
            )
            assert requested.status_code == 202
        async with authed_client(env["admin"]) as client:
            sent = await client.post(f"/api/v1/admin/users/{invited.id}/invitation")
            assert sent.status_code == 200, sent.text
    finally:
        app.state.settings = previous
    outbox = await _outbox(db_session)
    assert [row.template_key for row in outbox] == ["password_reset", "invitation"]
    for row in outbox:
        await handle_email_job(
            db_session,
            SchedulerJob(kind="email.send", payload={"outbox_id": row.id}),
            settings,
        )
    for row in outbox:
        await db_session.refresh(row)
        assert row.status == "sent", row.last_error
    assert len(fake_smtp.messages) == 2


async def test_queued_mail_cancelled_when_address_or_account_changes(db_session, fake_smtp) -> None:
    """Residual low: stale recipient address / disabled account never sends."""
    user = User(
        username="address-change",
        display_name="Address Change",
        email="old-address@example.test",
    )
    db_session.add(user)
    await db_session.commit()
    first = await _queue_test_email(db_session, user, "address-change-1")
    user.email = "new-address@example.test"
    await db_session.commit()
    settings = fake_smtp_settings(fake_smtp.port)
    await handle_email_job(
        db_session, SchedulerJob(kind="email.send", payload={"outbox_id": first.id}), settings
    )
    await db_session.refresh(first)
    assert first.status == "cancelled"
    assert first.last_error == "recipient address changed"

    second = await _queue_test_email(db_session, user, "address-change-2")
    user.is_disabled = True
    await db_session.commit()
    await handle_email_job(
        db_session, SchedulerJob(kind="email.send", payload={"outbox_id": second.id}), settings
    )
    await db_session.refresh(second)
    assert second.status == "cancelled"
    assert second.last_error == "account unavailable"
    assert fake_smtp.messages == []


async def test_digest_scan_falls_back_for_invalid_stored_timezone(db_session) -> None:
    """Residual low: an unknown stored zone must not break the whole scan."""
    user = User(username="bad-zone", display_name="Bad Zone", email="bad-zone@example.test")
    db_session.add(user)
    await db_session.flush()
    db_session.add(
        NotificationPreference(
            user_id=user.id,
            digest_cadence="daily",
            digest_hour=0,
            timezone="No/SuchZone",
        )
    )
    db_session.add(Notification(user_id=user.id, type="comment", title="Zone item"))
    await db_session.commit()
    moment = datetime.now(UTC) + timedelta(hours=1)
    assert await scan_notification_digests(db_session, email_settings(), now=moment) == 1


async def test_token_purge_is_bounded_and_reports_true_count(db_session) -> None:
    """Residual low: token sweep obeys batch/max bounds and reports reality."""
    from app.retention import purge_expired_email_tokens

    user = User(username="token-purge", display_name="Token Purge")
    db_session.add(user)
    await db_session.flush()
    old = utcnow() - timedelta(days=400)
    for index in range(3):
        db_session.add(
            NotificationUnsubscribeToken(
                user_id=user.id,
                token_hash=f"{index:064d}",
                expires_at=old,
                created_at=old,
                updated_at=old,
            )
        )
    await db_session.commit()
    now = utcnow()
    assert await purge_expired_email_tokens(db_session, now=now, batch_size=1, max_per_run=2) == 2
    assert await purge_expired_email_tokens(db_session, now=now, batch_size=1, max_per_run=2) == 1
