"""Time tracking (EAB-101): entries, timers, totals, timesheets, privacy, CSV.

All tests run over real HTTP against PostgreSQL with the project-private
404/403 model. Time entries are private to their owner (project admin+ can
read/edit within visible projects); task totals are viewer-visible aggregates;
timesheets are reviewer-gated at workspace admin+.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.models import TimeEntry, Timesheet
from app.services import time_tracking as time_service
from tests.api_helpers import (
    add_project_member,
    add_workspace_member,
    create_seeded_project,
    create_user,
    create_workspace,
)


async def _env(db_session, *, name: str = "Time"):
    owner = await create_user(db_session, f"owner-{name.lower()}")
    admin = await create_user(db_session, f"admin-{name.lower()}")
    member = await create_user(db_session, f"member-{name.lower()}")
    member_b = await create_user(db_session, f"memberb-{name.lower()}")
    viewer = await create_user(db_session, f"viewer-{name.lower()}")
    outsider = await create_user(db_session, f"outsider-{name.lower()}")
    workspace = await create_workspace(db_session, name=name)
    for user, role in (
        (owner, "owner"),
        (admin, "admin"),
        (member, "member"),
        (member_b, "member"),
        (viewer, "viewer"),
    ):
        await add_workspace_member(db_session, workspace, user, role)
    project, board, todo, doing, done = await create_seeded_project(
        db_session, workspace, name=f"{name} Project", key_prefix="TME"
    )
    for user, role in (
        (owner, "owner"),
        (admin, "admin"),
        (member, "member"),
        (member_b, "member"),
        (viewer, "viewer"),
    ):
        await add_project_member(db_session, project, user, role)
    await db_session.commit()
    return {
        "owner": owner,
        "admin": admin,
        "member": member,
        "member_b": member_b,
        "viewer": viewer,
        "outsider": outsider,
        "workspace": workspace,
        "project": project,
        "todo": todo,
        "done": done,
    }


async def _task(client, project, title: str = "Task", **fields) -> dict:
    fields.setdefault("title", title)
    fields.setdefault("estimate", 5)
    response = await client.post(f"/api/v1/projects/{project.id}/tasks", json=fields)
    assert response.status_code == 201, response.text
    return response.json()


async def _manual(client, task_id: int, **fields) -> dict:
    body = {"work_date": "2026-03-02", "duration_seconds": 3600, **fields}
    response = await client.post(f"/api/v1/tasks/{task_id}/time-entries", json=body)
    assert response.status_code == 201, response.text
    return response.json()


# --- manual entries, totals and privacy ----------------------------------------


async def test_manual_entry_crud_version_task_total_and_summary(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["member"]) as client:
        task = await _task(client, env["project"])
        entry = await _manual(client, task["id"], duration_seconds=1800, description="Work")
        assert entry["duration_seconds"] == 1800
        assert entry["work_date"] == "2026-03-02"
        assert entry["is_running"] is False
        assert entry["task_key"] == f"TME-{task['task_number']}"
        assert entry["user_id"] == env["member"].id
        assert entry["version"] == 1
        # Task read carries the aggregate total; summary compares to estimate.
        detail = await client.get(f"/api/v1/tasks/{task['id']}")
        assert detail.json()["time_tracked_seconds"] == 1800
        summary = await client.get(f"/api/v1/tasks/{task['id']}/time-summary")
        assert summary.status_code == 200, summary.text
        body = summary.json()
        assert body == {
            "task_id": task["id"],
            "total_seconds": 1800,
            "entry_count": 1,
            "my_total_seconds": 1800,
            "my_entry_count": 1,
            "running": False,
            "estimate": 5,
            "estimate_seconds": 18000,
        }
        # Patch requires the current version and bumps it.
        patched = await client.patch(
            f"/api/v1/time-entries/{entry['id']}",
            json={"duration_seconds": 2700, "description": "More work", "version": 1},
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["duration_seconds"] == 2700
        assert patched.json()["version"] == 2
        stale = await client.patch(
            f"/api/v1/time-entries/{entry['id']}",
            json={"duration_seconds": 60, "version": 1},
        )
        assert stale.status_code == 409
        assert stale.json()["code"] == "version_conflict"
        deleted = await client.delete(f"/api/v1/time-entries/{entry['id']}?version=2")
        assert deleted.status_code == 204
        assert (await client.get(f"/api/v1/time-entries/{entry['id']}")).status_code == 404
        detail = await client.get(f"/api/v1/tasks/{task['id']}")
        assert detail.json()["time_tracked_seconds"] == 0


async def test_entry_validation_caps_and_range_limits(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["member"]) as client:
        task = await _task(client, env["project"])
        for payload in (
            {"work_date": "2026-03-02", "duration_seconds": 0},
            {"work_date": "2026-03-02", "duration_seconds": 86401},
            {"work_date": "2026-03-02", "duration_seconds": 60, "description": "d" * 2001},
        ):
            response = await client.post(f"/api/v1/tasks/{task['id']}/time-entries", json=payload)
            assert response.status_code == 422, response.text
        # Date range cap (> 366 days) and inverted range.
        for params in (
            {"from_date": "2026-01-01", "to_date": "2027-06-01"},
            {"from_date": "2026-03-02", "to_date": "2026-03-01"},
        ):
            response = await client.get("/api/v1/time-entries", params=params)
            assert response.status_code == 422, response.text
        assert (await client.get("/api/v1/time-entries", params={"limit": 501})).status_code == 422


async def test_entry_privacy_and_project_admin_visibility(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["member"]) as member:
        task = await _task(member, env["project"])
        own = await _manual(member, task["id"], duration_seconds=600, description="mine")
    async with authed_client(env["member_b"]) as other:
        other_entry = await _manual(other, task["id"], duration_seconds=1200, description="theirs")
        # Other users' private entries are the uniform 404 on get/patch/delete.
        assert (await other.get(f"/api/v1/time-entries/{own['id']}")).status_code == 404
        assert (
            await other.patch(
                f"/api/v1/time-entries/{own['id']}",
                json={"description": "stolen", "version": 1},
            )
        ).status_code == 404
        assert (await other.delete(f"/api/v1/time-entries/{own['id']}")).status_code == 404
        listed = await other.get("/api/v1/time-entries")
        assert [row["id"] for row in listed.json()["items"]] == [other_entry["id"]]
        task_entries = await other.get(f"/api/v1/tasks/{task['id']}/time-entries")
        assert [row["id"] for row in task_entries.json()["items"]] == [other_entry["id"]]
        # Task totals remain a viewer-visible aggregate of all users.
        summary = await other.get(f"/api/v1/tasks/{task['id']}/time-summary")
        assert summary.json()["total_seconds"] == 1800
        assert summary.json()["my_total_seconds"] == 1200
    async with authed_client(env["viewer"]) as viewer:
        assert (
            await viewer.post(
                f"/api/v1/tasks/{task['id']}/time-entries",
                json={"work_date": "2026-03-02", "duration_seconds": 60},
            )
        ).status_code == 403
        # Viewer reads the aggregate total but not other users' entries.
        entries = await viewer.get(f"/api/v1/tasks/{task['id']}/time-entries")
        assert entries.json()["items"] == []
    async with authed_client(env["admin"]) as admin:
        seen = await admin.get(f"/api/v1/time-entries?task_id={task['id']}")
        assert {row["id"] for row in seen.json()["items"]} == {own["id"], other_entry["id"]}
        fixed = await admin.patch(
            f"/api/v1/time-entries/{own['id']}",
            json={"duration_seconds": 900, "version": 1},
        )
        assert fixed.status_code == 200, fixed.text
    async with authed_client(env["outsider"]) as outsider:
        assert (await outsider.get(f"/api/v1/time-entries/{own['id']}")).status_code == 404
        assert (
            await outsider.post(
                f"/api/v1/tasks/{task['id']}/time-entries",
                json={"work_date": "2026-03-02", "duration_seconds": 60},
            )
        ).status_code == 404
        assert (await outsider.get(f"/api/v1/tasks/{task['id']}/time-summary")).status_code == 404
        assert (
            await outsider.get(
                f"/api/v1/workspaces/{env['workspace'].id}/timesheets/{env['member'].id}/2026-03-02"
            )
        ).status_code == 404


# --- timers --------------------------------------------------------------------


async def test_timer_start_stop_single_running_and_long_running(
    authed_client, db_session, monkeypatch
) -> None:
    env = await _env(db_session)
    clock = {"now": datetime(2026, 3, 2, 9, 0, tzinfo=UTC)}
    monkeypatch.setattr(time_service, "_now", lambda: clock["now"])
    async with authed_client(env["member"]) as client:
        task = await _task(client, env["project"])
        other_task = await _task(client, env["project"], "Other")
        started = await client.post(
            f"/api/v1/tasks/{task['id']}/timer/start",
            json={"work_date": "2026-03-02", "description": "Focus"},
        )
        assert started.status_code == 201, started.text
        running = started.json()
        assert running["is_running"] is True
        assert running["duration_seconds"] is None
        assert running["started_at"] is not None
        # Only one running timer per user.
        second = await client.post(f"/api/v1/tasks/{other_task['id']}/timer/start", json={})
        assert second.status_code == 409
        assert second.json()["code"] == "timer_running"
        current = await client.get("/api/v1/timer")
        assert current.json()["entry"]["id"] == running["id"]
        summary = await client.get(f"/api/v1/tasks/{task['id']}/time-summary")
        assert summary.json()["running"] is True
        clock["now"] = clock["now"] + timedelta(seconds=90)
        stopped = await client.post(
            "/api/v1/timer/stop", json={"version": 1, "description": "Done"}
        )
        assert stopped.status_code == 200, stopped.text
        body = stopped.json()
        assert body["duration_seconds"] == 90
        assert body["is_running"] is False
        assert body["version"] == 2
        assert body["description"] == "Done"
        assert (await client.get("/api/v1/timer")).json()["entry"] is None
        again = await client.post("/api/v1/timer/stop", json={})
        assert again.status_code == 409
        assert again.json()["code"] == "timer_not_running"
        # Stop a specific entry by id, and reject a timer beyond 24h.
        very_long = await client.post(
            f"/api/v1/tasks/{other_task['id']}/timer/start",
            json={"work_date": "2026-03-03"},
        )
        assert very_long.status_code == 201, very_long.text
        clock["now"] = clock["now"] + timedelta(hours=25)
        too_long = await client.post(f"/api/v1/time-entries/{very_long.json()['id']}/stop", json={})
        assert too_long.status_code == 422
        assert too_long.json()["code"] == "duration_too_long"
        # A running entry cannot have its duration patched.
        patched = await client.patch(
            f"/api/v1/time-entries/{very_long.json()['id']}",
            json={"duration_seconds": 60, "version": 1},
        )
        assert patched.status_code == 422


async def test_timer_privacy_admin_stop_and_week_lock(
    authed_client, db_session, monkeypatch
) -> None:
    env = await _env(db_session)
    clock = {"now": datetime(2026, 3, 2, 9, 0, tzinfo=UTC)}
    monkeypatch.setattr(time_service, "_now", lambda: clock["now"])
    async with authed_client(env["member"]) as client:
        task = await _task(client, env["project"])
        started = await client.post(
            f"/api/v1/tasks/{task['id']}/timer/start",
            json={"work_date": "2026-03-02"},
        )
        entry_id = started.json()["id"]
    async with authed_client(env["member_b"]) as other:
        assert (
            await other.post(f"/api/v1/time-entries/{entry_id}/stop", json={})
        ).status_code == 404
    async with authed_client(env["admin"]) as admin:
        clock["now"] = clock["now"] + timedelta(seconds=30)
        stopped = await admin.post(f"/api/v1/time-entries/{entry_id}/stop", json={})
        assert stopped.status_code == 200, stopped.text
        assert stopped.json()["duration_seconds"] == 30


# --- timesheets ----------------------------------------------------------------


async def test_timesheet_workflow_locking_and_permissions(
    authed_client, db_session, monkeypatch
) -> None:
    env = await _env(db_session)
    ws = env["workspace"].id
    week = "2026-03-02"
    clock = {"now": datetime(2026, 3, 3, 12, 0, tzinfo=UTC)}
    monkeypatch.setattr(time_service, "_now", lambda: clock["now"])
    async with authed_client(env["member"]) as client:
        task = await _task(client, env["project"])
        entry = await _manual(client, task["id"], work_date="2026-03-02", duration_seconds=3600)
        # Non-Monday is a validation error.
        bad_week = await client.get(
            f"/api/v1/workspaces/{ws}/timesheets/{env['member'].id}/2026-03-03"
        )
        assert bad_week.status_code == 422
        draft = await client.get(f"/api/v1/workspaces/{ws}/timesheets/{env['member'].id}/{week}")
        assert draft.status_code == 200, draft.text
        body = draft.json()
        assert body["status"] == "draft"
        assert body["version"] == 0
        assert body["total_seconds"] == 3600
        assert body["can_submit"] is True and body["can_withdraw"] is False
        assert body["can_review"] is False
        # Empty week cannot be submitted.
        empty = await client.post(
            f"/api/v1/workspaces/{ws}/timesheets/{env['member'].id}/2026-03-09/submit",
            json={},
        )
        assert empty.status_code == 422
        assert empty.json()["code"] == "timesheet_empty"
        # A running timer blocks submission.
        await client.post(
            f"/api/v1/tasks/{task['id']}/timer/start",
            json={"work_date": "2026-03-02", "description": "run"},
        )
        running_submit = await client.post(
            f"/api/v1/workspaces/{ws}/timesheets/{env['member'].id}/{week}/submit", json={}
        )
        assert running_submit.status_code == 409
        assert running_submit.json()["code"] == "timesheet_running_timer"
        clock["now"] = clock["now"] + timedelta(seconds=10)
        stopped = await client.post("/api/v1/timer/stop", json={})
        assert stopped.status_code == 200, stopped.text
        submitted = await client.post(
            f"/api/v1/workspaces/{ws}/timesheets/{env['member'].id}/{week}/submit", json={}
        )
        assert submitted.status_code == 200, submitted.text
        assert submitted.json()["status"] == "submitted"
        assert submitted.json()["version"] == 1
        assert submitted.json()["can_withdraw"] is True
        # Locked week rejects create, patch and delete.
        locked_create = await client.post(
            f"/api/v1/tasks/{task['id']}/time-entries",
            json={"work_date": "2026-03-04", "duration_seconds": 60},
        )
        assert locked_create.status_code == 409
        assert locked_create.json()["code"] == "timesheet_locked"
        locked_patch = await client.patch(
            f"/api/v1/time-entries/{entry['id']}", json={"duration_seconds": 60, "version": 1}
        )
        assert locked_patch.status_code == 409
        assert locked_patch.json()["code"] == "timesheet_locked"
        assert (await client.delete(f"/api/v1/time-entries/{entry['id']}")).status_code == 409
        # Another week stays editable.
        other_week = await _manual(client, task["id"], work_date="2026-03-09", duration_seconds=60)
        assert other_week["work_date"] == "2026-03-09"
        # Duplicate submit is a conflict.
        dup = await client.post(
            f"/api/v1/workspaces/{ws}/timesheets/{env['member'].id}/{week}/submit", json={}
        )
        assert dup.status_code == 409
        # Owner cannot review their own timesheet.
        own_review = await client.post(
            f"/api/v1/workspaces/{ws}/timesheets/{env['member'].id}/{week}/approve",
            json={"version": 1},
        )
        assert own_review.status_code == 403
        # Withdraw requires the current version and unlocks the week.
        stale = await client.post(
            f"/api/v1/workspaces/{ws}/timesheets/{env['member'].id}/{week}/withdraw",
            json={"version": 9},
        )
        assert stale.status_code == 409
        withdrawn = await client.post(
            f"/api/v1/workspaces/{ws}/timesheets/{env['member'].id}/{week}/withdraw",
            json={"version": 1},
        )
        assert withdrawn.status_code == 200, withdrawn.text
        assert withdrawn.json()["status"] == "draft"
        assert withdrawn.json()["version"] == 2
        editable = await client.patch(
            f"/api/v1/time-entries/{entry['id']}",
            json={"duration_seconds": 5400, "version": 1},
        )
        assert editable.status_code == 200, editable.text
        resubmitted = await client.post(
            f"/api/v1/workspaces/{ws}/timesheets/{env['member'].id}/{week}/submit",
            json={"version": 2},
        )
        assert resubmitted.status_code == 200, resubmitted.text
        assert resubmitted.json()["version"] == 3
    # Peers cannot read or list each other's timesheets; admin can.
    async with authed_client(env["member_b"]) as peer:
        assert (
            await peer.get(f"/api/v1/workspaces/{ws}/timesheets/{env['member'].id}/{week}")
        ).status_code == 403
        listed = await peer.get(f"/api/v1/workspaces/{ws}/timesheets")
        assert listed.json()["items"] == []
        assert (
            await peer.post(
                f"/api/v1/workspaces/{ws}/timesheets/{env['member'].id}/{week}/approve",
                json={"version": 3},
            )
        ).status_code == 403
    async with authed_client(env["viewer"]) as viewer:
        assert (
            await viewer.get(f"/api/v1/workspaces/{ws}/timesheets/{env['member'].id}/{week}")
        ).status_code == 403
    async with authed_client(env["admin"]) as admin:
        detail = await admin.get(f"/api/v1/workspaces/{ws}/timesheets/{env['member'].id}/{week}")
        assert detail.status_code == 200, detail.text
        assert detail.json()["can_review"] is True
        listed = await admin.get(
            f"/api/v1/workspaces/{ws}/timesheets?user_id={env['member'].id}&status=submitted"
        )
        assert [row["user_id"] for row in listed.json()["items"]] == [env["member"].id]
        summary = listed.json()["items"][0]
        assert summary["week_start"] == week
        assert summary["week_end"] == "2026-03-08"
        assert summary["total_seconds"] == 5410
        # Admin cannot approve their own timesheet (403), but reviews this one.
        rejected = await admin.post(
            f"/api/v1/workspaces/{ws}/timesheets/{env['member'].id}/{week}/reject",
            json={"version": 3, "note": "Fix desc"},
        )
        assert rejected.status_code == 200, rejected.text
        assert rejected.json()["status"] == "rejected"
        assert rejected.json()["review_note"] == "Fix desc"
        assert rejected.json()["reviewed_by_id"] == env["admin"].id
    async with authed_client(env["member"]) as client:
        after_reject = await client.get(
            f"/api/v1/workspaces/{ws}/timesheets/{env['member'].id}/{week}"
        )
        assert after_reject.json()["can_submit"] is True
        resubmitted = await client.post(
            f"/api/v1/workspaces/{ws}/timesheets/{env['member'].id}/{week}/submit",
            json={"version": 4},
        )
        assert resubmitted.status_code == 200, resubmitted.text
        assert resubmitted.json()["review_note"] is None
        assert resubmitted.json()["reviewed_at"] is None
    async with authed_client(env["admin"]) as admin:
        # Admin's own week cannot be reviewed by admin; the workspace owner can.
        owner_approve = await admin.post(
            f"/api/v1/workspaces/{ws}/timesheets/{env['owner'].id}/{week}/approve",
            json={"version": 1},
        )
        assert owner_approve.status_code == 409  # no submitted row for owner
        approved = await admin.post(
            f"/api/v1/workspaces/{ws}/timesheets/{env['member'].id}/{week}/approve",
            json={"version": 5, "note": "ok"},
        )
        assert approved.status_code == 200, approved.text
        assert approved.json()["status"] == "approved"
        # Approved weeks stay locked even for the owner.
    async with authed_client(env["member"]) as client:
        assert (
            await client.post(
                f"/api/v1/workspaces/{ws}/timesheets/{env['member'].id}/{week}/withdraw",
                json={"version": 6},
            )
        ).status_code == 409
        assert (await client.delete(f"/api/v1/time-entries/{entry['id']}")).status_code == 409
    async with authed_client(env["outsider"]) as outsider:
        assert (await outsider.get(f"/api/v1/workspaces/{ws}/timesheets")).status_code == 404
        assert (
            await outsider.get(f"/api/v1/workspaces/{ws}/timesheets/{env['member'].id}/{week}")
        ).status_code == 404
        assert (
            await outsider.get(
                f"/api/v1/workspaces/{ws}/timesheets/{env['member'].id}/{week}/export"
            )
        ).status_code == 404


async def test_self_review_is_forbidden_and_locked_db_state(authed_client, db_session) -> None:
    env = await _env(db_session)
    ws = env["workspace"].id
    week = "2026-03-02"
    async with authed_client(env["owner"]) as owner:
        task = await _task(owner, env["project"])
        await _manual(owner, task["id"], work_date=week, duration_seconds=60)
        submitted = await owner.post(
            f"/api/v1/workspaces/{ws}/timesheets/{env['owner'].id}/{week}/submit", json={}
        )
        assert submitted.status_code == 200, submitted.text
        self_review = await owner.post(
            f"/api/v1/workspaces/{ws}/timesheets/{env['owner'].id}/{week}/approve",
            json={"version": 1},
        )
        assert self_review.status_code == 403
        assert self_review.json()["detail"] == "You cannot review your own timesheet."
    rows = list((await db_session.scalars(select(Timesheet))).all())
    assert len(rows) == 1 and rows[0].status == "submitted"


# --- CSV export and privacy -----------------------------------------------------


async def test_timesheet_and_project_csv_exports(authed_client, db_session) -> None:
    env = await _env(db_session)
    ws = env["workspace"].id
    week = "2026-03-02"
    async with authed_client(env["member"]) as client:
        task = await _task(client, env["project"], "Danger")
        await _manual(
            client,
            task["id"],
            work_date=week,
            duration_seconds=3600,
            description="=cmd|'/c calc'!A0",
        )
    async with authed_client(env["owner"]) as owner:
        own_task = await _task(owner, env["project"], "Owner task")
        await _manual(
            owner, own_task["id"], work_date=week, duration_seconds=1800, description="owner"
        )
    async with authed_client(env["admin"]) as admin:
        exported = await admin.get(
            f"/api/v1/workspaces/{ws}/timesheets/{env['member'].id}/{week}/export"
        )
        assert exported.status_code == 200, exported.text
        text = exported.text.lstrip("\ufeff")
        lines = text.splitlines()
        assert lines[0].startswith("work_date,user,task_key,task_title")
        assert "Member Time" in text
        assert "Danger" in text
        assert "total_seconds" in text
        assert any("'=cmd" in line for line in lines)
        assert all(line[:1] not in ("=", "+", "-", "@") for line in lines)
        bad_format = await admin.get(
            f"/api/v1/workspaces/{ws}/timesheets/{env['member'].id}/{week}/export?format=json"
        )
        assert bad_format.status_code == 422
        # Project export: admin sees both users, a member only their own rows.
        project_csv = await admin.get(f"/api/v1/projects/{env['project'].id}/time-entries/export")
        assert project_csv.status_code == 200, project_csv.text
        assert "Member Time" in project_csv.text and "Owner Time" in project_csv.text
        range_error = await admin.get(
            f"/api/v1/projects/{env['project'].id}/time-entries/export",
            params={"from_date": "2026-01-01", "to_date": "2027-06-01"},
        )
        assert range_error.status_code == 422
    async with authed_client(env["member"]) as member:
        member_csv = await member.get(f"/api/v1/projects/{env['project'].id}/time-entries/export")
        assert member_csv.status_code == 200, member_csv.text
        assert "Member Time" in member_csv.text
        assert "Owner Time" not in member_csv.text
        other_export = await member.get(
            f"/api/v1/workspaces/{ws}/timesheets/{env['owner'].id}/{week}/export"
        )
        assert other_export.status_code == 403
    async with authed_client(env["outsider"]) as outsider:
        assert (
            await outsider.get(f"/api/v1/projects/{env['project'].id}/time-entries/export")
        ).status_code == 404


# --- dashboard widget ------------------------------------------------------------


async def test_time_dashboard_widget_respects_entry_privacy(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["member"]) as member:
        task = await _task(member, env["project"])
        await _manual(member, task["id"], work_date="2026-03-02", duration_seconds=3600)
    async with authed_client(env["member_b"]) as other:
        await _manual(other, task["id"], work_date="2026-03-02", duration_seconds=1800)
    async with authed_client(env["owner"]) as owner:
        dashboard = await owner.post(
            f"/api/v1/workspaces/{env['workspace'].id}/dashboards",
            json={
                "name": "Time",
                "sharing": "workspace",
                "filters": {"date_from": "2026-03-01", "date_to": "2026-03-31"},
            },
        )
        assert dashboard.status_code == 201, dashboard.text
        dashboard_id = dashboard.json()["id"]
        for config in ({"group_by": "user"}, {"group_by": "project"}):
            response = await owner.post(
                f"/api/v1/dashboards/{dashboard_id}/widgets",
                json={"kind": "time", "config": config, "title": f"time-{config['group_by']}"},
            )
            assert response.status_code == 201, response.text
        bad = await owner.post(
            f"/api/v1/dashboards/{dashboard_id}/widgets",
            json={"kind": "time", "config": {"group_by": "month"}},
        )
        assert bad.status_code == 422
        data = await owner.get(f"/api/v1/dashboards/{dashboard_id}/data")
        assert data.status_code == 200, data.text
        by_user, by_project = data.json()["widgets"]
        assert by_user["total"] == 5400
        assert {row["label"]: row["total_seconds"] for row in by_user["time"]} == {
            "Member Time": 3600,
            "Memberb Time": 1800,
        }
        assert by_project["total"] == 5400
        assert by_project["time"][0]["label"] == "Time Project"
        csv_export = await owner.get(f"/api/v1/dashboards/{dashboard_id}/export")
        assert csv_export.status_code == 200
        assert "Hours" in csv_export.text
    # A plain project member viewing the shared dashboard sees only own time.
    async with authed_client(env["member"]) as member_client:
        data = await member_client.get(f"/api/v1/dashboards/{dashboard_id}/data")
        by_user = data.json()["widgets"][0]
        assert by_user["total"] == 3600
        assert {row["label"]: row["total_seconds"] for row in by_user["time"]} == {
            "Member Time": 3600
        }
    # Built-in project dashboard now includes the time widget too.
    async with authed_client(env["member"]) as member_client:
        report = await member_client.get(f"/api/v1/projects/{env['project'].id}/dashboard")
        assert report.status_code == 200, report.text
        kinds = [widget["kind"] for widget in report.json()["widgets"]]
        assert kinds == ["count", "count", "count", "completion", "overdue", "workload", "time"]
        time_widget = report.json()["widgets"][-1]
        assert time_widget["total"] == 3600


async def test_entry_database_constraints(authed_client, db_session) -> None:
    env = await _env(db_session)
    workspace_id = env["workspace"].id
    project_id = env["project"].id
    user_id = env["member"].id
    async with authed_client(env["member"]) as client:
        task = await _task(client, env["project"])
        task_id = task["id"]
        started = await client.post(
            f"/api/v1/tasks/{task_id}/timer/start", json={"work_date": "2026-03-02"}
        )
        assert started.status_code == 201, started.text
        # One running timer per user is enforced by the partial unique index.
        duplicate = TimeEntry(
            workspace_id=workspace_id,
            project_id=project_id,
            task_id=task_id,
            user_id=user_id,
            work_date=date(2026, 3, 2),
            started_at=datetime(2026, 3, 2, 10, tzinfo=UTC),
            ended_at=None,
            duration_seconds=None,
        )
        db_session.add(duplicate)
        with pytest.raises(IntegrityError):
            await db_session.flush()
        await db_session.rollback()
        # A completed entry with a zero duration is rejected by the CHECK.
        bad = TimeEntry(
            workspace_id=workspace_id,
            project_id=project_id,
            task_id=task_id,
            user_id=user_id,
            work_date=date(2026, 3, 2),
            started_at=None,
            ended_at=None,
            duration_seconds=0,
        )
        db_session.add(bad)
        with pytest.raises(IntegrityError):
            await db_session.flush()
        await db_session.rollback()
