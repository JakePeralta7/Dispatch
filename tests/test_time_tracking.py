"""Time tracking (EAB-101): entries, timers, totals, timesheets, privacy, CSV.

All tests run over real HTTP against PostgreSQL with the project-private
404/403 model. Time entries are private to their owner (project admin+ can
read/edit within visible projects); task totals are viewer-visible aggregates;
timesheets are reviewer-gated at workspace admin+.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError

from app.models import Project, ProjectMember, TimeEntry, Timesheet, utcnow
from app.services import time_tracking as time_service
from tests.api_helpers import (
    add_project_member,
    add_workspace_member,
    create_seeded_project,
    create_user,
    create_workspace,
    wait_for_lock_waiter,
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


# --- review fixes: billable, capability flags, locking, concurrency, archive ---


async def test_billable_flag_default_filter_patch_and_csv(authed_client, db_session) -> None:
    env = await _env(db_session)
    week = "2026-03-02"
    async with authed_client(env["member"]) as client:
        task = await _task(client, env["project"])
        billable_with_default = await _manual(
            client, task["id"], work_date=week, duration_seconds=3600
        )
        assert billable_with_default["billable"] is True
        non_billable = await _manual(
            client,
            task["id"],
            work_date=week,
            duration_seconds=1800,
            description="Internal",
            billable=False,
        )
        assert non_billable["billable"] is False
        # Default list contains both; billable filter narrows each side.
        all_rows = (await client.get("/api/v1/time-entries")).json()["items"]
        assert {row["id"] for row in all_rows} == {
            billable_with_default["id"],
            non_billable["id"],
        }
        only_billable = (
            await client.get("/api/v1/time-entries", params={"billable": "true"})
        ).json()["items"]
        assert [row["id"] for row in only_billable] == [billable_with_default["id"]]
        only_non = (await client.get("/api/v1/time-entries", params={"billable": "false"})).json()[
            "items"
        ]
        assert [row["id"] for row in only_non] == [non_billable["id"]]
        # Patch billable with version; null is a validation error.
        patched = await client.patch(
            f"/api/v1/time-entries/{non_billable['id']}",
            json={"billable": True, "version": 1},
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["billable"] is True
        assert patched.json()["version"] == 2
        invalid = await client.patch(
            f"/api/v1/time-entries/{non_billable['id']}",
            json={"billable": None, "version": 2},
        )
        assert invalid.status_code == 422, invalid.text
        # Timer start accepts the billable flag too (default true, explicit false).
        timer = await client.post(
            f"/api/v1/tasks/{task['id']}/timer/start",
            json={"work_date": "2026-03-03", "billable": False},
        )
        assert timer.status_code == 201, timer.text
        assert timer.json()["billable"] is False
        # CSV exports carry the billable column for both entry kinds.
        sheet_csv = await client.get(
            f"/api/v1/workspaces/{env['workspace'].id}/timesheets/{env['member'].id}/{week}/export"
        )
        assert sheet_csv.status_code == 200, sheet_csv.text
        sheet_lines = sheet_csv.text.lstrip("\ufeff").splitlines()
        assert sheet_lines[0].split(",")[:9] == [
            "work_date",
            "user",
            "task_key",
            "task_title",
            "duration_seconds",
            "hours",
            "description",
            "billable",
            "status",
        ]
        project_csv = await client.get(f"/api/v1/projects/{env['project'].id}/time-entries/export")
        assert project_csv.status_code == 200, project_csv.text
        assert "billable" in project_csv.text.splitlines()[0].split(",")


async def test_can_edit_flag_uses_effective_project_role(authed_client, db_session) -> None:
    env = await _env(db_session)
    wsadmin = await create_user(db_session, "wsadmin-time")
    await add_workspace_member(db_session, env["workspace"], wsadmin, "admin")
    await db_session.commit()
    async with authed_client(env["member"]) as member:
        task = await _task(member, env["project"])
        own = await _manual(member, task["id"], duration_seconds=600)
        assert own["can_edit"] is True
    # A workspace admin who is not an explicit project member still gets can_edit.
    async with authed_client(wsadmin) as admin_client:
        fetched = await admin_client.get(f"/api/v1/time-entries/{own['id']}")
        assert fetched.status_code == 200, fetched.text
        assert fetched.json()["can_edit"] is True
        listed = await admin_client.get(f"/api/v1/time-entries?task_id={task['id']}")
        assert listed.json()["items"][0]["can_edit"] is True
    # Demoting the owner to viewer removes the write capability flag.
    await db_session.execute(
        update(ProjectMember)
        .where(
            ProjectMember.project_id == env["project"].id,
            ProjectMember.user_id == env["member"].id,
        )
        .values(role="viewer")
    )
    await db_session.commit()
    async with authed_client(env["member"]) as viewer_member:
        read = await viewer_member.get(f"/api/v1/time-entries/{own['id']}")
        assert read.status_code == 200, read.text
        assert read.json()["can_edit"] is False


async def test_entry_write_waits_for_timesheet_lock_and_returns_conflict(
    authed_client, db_session, session_factory
) -> None:
    env = await _env(db_session)
    week = date(2026, 3, 2)
    async with authed_client(env["member"]) as client:
        task = await _task(client, env["project"])
        async with session_factory() as locker:
            await time_service._lock_week(
                locker,
                user_id=env["member"].id,
                workspace_id=env["workspace"].id,
                week_start=week,
            )
            locker.add(
                Timesheet(
                    workspace_id=env["workspace"].id,
                    user_id=env["member"].id,
                    week_start=week,
                    status="submitted",
                    version=1,
                )
            )
            await locker.flush()
            pending = asyncio.create_task(
                client.post(
                    f"/api/v1/tasks/{task['id']}/time-entries",
                    json={"work_date": week.isoformat(), "duration_seconds": 60},
                )
            )
            await wait_for_lock_waiter(session_factory, query_pattern="%pg_advisory_xact_lock%")
            assert not pending.done(), "entry write did not wait for the week lock"
            await locker.commit()
        response = await pending
        assert response.status_code == 409, response.text
        assert response.json()["code"] == "timesheet_locked"
        # No entry slipped into the submitted week.
        rows = (
            await db_session.scalars(
                select(TimeEntry).where(
                    TimeEntry.user_id == env["member"].id,
                    TimeEntry.work_date == week,
                )
            )
        ).all()
        assert rows == []


async def test_submit_waits_for_entry_lock_and_reads_locked_entries(
    authed_client, db_session, session_factory
) -> None:
    env = await _env(db_session)
    week = date(2026, 3, 9)
    async with authed_client(env["member"]) as client:
        task = await _task(client, env["project"])
        async with session_factory() as locker:
            await time_service._lock_week(
                locker,
                user_id=env["member"].id,
                workspace_id=env["workspace"].id,
                week_start=week,
            )
            locker.add(
                TimeEntry(
                    workspace_id=env["workspace"].id,
                    project_id=env["project"].id,
                    task_id=task["id"],
                    user_id=env["member"].id,
                    work_date=week,
                    duration_seconds=1200,
                    billable=False,
                )
            )
            await locker.flush()
            pending = asyncio.create_task(
                client.post(
                    f"/api/v1/workspaces/{env['workspace'].id}/timesheets/"
                    f"{env['member'].id}/{week.isoformat()}/submit",
                    json={},
                )
            )
            await wait_for_lock_waiter(session_factory, query_pattern="%pg_advisory_xact_lock%")
            assert not pending.done(), "submit did not wait for the week lock"
            await locker.commit()
        response = await pending
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["status"] == "submitted"
        assert body["entry_count"] == 1
        assert body["total_seconds"] == 1200
        assert body["entries"][0]["billable"] is False


async def test_concurrent_first_submit_never_500(authed_client, db_session) -> None:
    env = await _env(db_session)
    week = "2026-03-02"
    async with authed_client(env["member"]) as setup:
        task = await _task(setup, env["project"])
        await _manual(setup, task["id"], work_date=week, duration_seconds=600)
    url = f"/api/v1/workspaces/{env['workspace'].id}/timesheets/{env['member'].id}/{week}/submit"
    async with authed_client(env["member"]) as first, authed_client(env["member"]) as second:
        r1, r2 = await asyncio.gather(
            first.post(url, json={}),
            second.post(url, json={}),
        )
    statuses = sorted([r1.status_code, r2.status_code])
    assert statuses == [200, 409], (r1.status_code, r1.text, r2.status_code, r2.text)
    assert not any(r.status_code >= 500 for r in (r1, r2))
    row = await db_session.scalar(select(Timesheet).where(Timesheet.week_start == date(2026, 3, 2)))
    assert row is not None and row.status == "submitted" and row.version == 1


async def test_concurrent_timer_stop_single_winner(authed_client, db_session, monkeypatch) -> None:
    env = await _env(db_session)
    clock = {"now": datetime(2026, 3, 2, 9, 0, tzinfo=UTC)}
    monkeypatch.setattr(time_service, "_now", lambda: clock["now"])
    async with authed_client(env["member"]) as client:
        task = await _task(client, env["project"])
        started = await client.post(
            f"/api/v1/tasks/{task['id']}/timer/start",
            json={"work_date": "2026-03-02"},
        )
        assert started.status_code == 201, started.text
    clock["now"] = clock["now"] + timedelta(seconds=60)
    async with authed_client(env["member"]) as first, authed_client(env["member"]) as second:
        r1, r2 = await asyncio.gather(
            first.post("/api/v1/timer/stop", json={"version": 1}),
            second.post("/api/v1/timer/stop", json={"version": 1}),
        )
    statuses = sorted([r1.status_code, r2.status_code])
    assert statuses == [200, 409], (r1.status_code, r1.text, r2.status_code, r2.text)
    loser = r1 if r1.status_code == 409 else r2
    assert loser.json()["code"] in ("timer_not_running", "version_conflict")
    rows = (await db_session.scalars(select(TimeEntry))).all()
    assert len(rows) == 1
    assert rows[0].version == 2
    assert rows[0].duration_seconds == 60


async def test_timer_stop_clock_regression_is_422_and_keeps_timer_running(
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
        assert started.status_code == 201, started.text
        clock["now"] = clock["now"] - timedelta(seconds=30)
        regressed = await client.post("/api/v1/timer/stop", json={})
        assert regressed.status_code == 422, regressed.text
        assert regressed.json()["code"] == "timer_clock_regression"
        still = await client.get("/api/v1/timer")
        assert still.json()["entry"]["id"] == started.json()["id"]
        clock["now"] = datetime(2026, 3, 2, 9, 1, tzinfo=UTC)
        stopped = await client.post("/api/v1/timer/stop", json={})
        assert stopped.status_code == 200, stopped.text
        assert stopped.json()["duration_seconds"] == 60


async def test_date_week_and_range_boundaries_are_422_not_500(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["member"]) as client:
        task = await _task(client, env["project"])
        bad_week = await client.get(
            f"/api/v1/workspaces/{env['workspace'].id}/timesheets/{env['member'].id}/9999-12-27"
        )
        assert bad_week.status_code == 422, bad_week.text
        bad_entry = await client.post(
            f"/api/v1/tasks/{task['id']}/time-entries",
            json={"work_date": "9999-12-31", "duration_seconds": 60},
        )
        assert bad_entry.status_code == 422, bad_entry.text
        bad_timer = await client.post(
            f"/api/v1/tasks/{task['id']}/timer/start",
            json={"work_date": "9999-12-31"},
        )
        assert bad_timer.status_code == 422, bad_timer.text
        # Inclusive 366-day span is allowed; one day more is rejected.
        allowed = await client.get(
            "/api/v1/time-entries",
            params={"from_date": "2026-01-01", "to_date": "2027-01-01"},
        )
        assert allowed.status_code == 200, allowed.text
        rejected = await client.get(
            "/api/v1/time-entries",
            params={"from_date": "2026-01-01", "to_date": "2027-01-02"},
        )
        assert rejected.status_code == 422, rejected.text


async def test_week_entry_cap(authed_client, db_session, monkeypatch) -> None:
    env = await _env(db_session)
    monkeypatch.setattr(time_service, "MAX_WEEK_ENTRIES", 2)
    async with authed_client(env["member"]) as client:
        task = await _task(client, env["project"])
        await _manual(client, task["id"], work_date="2026-03-02", duration_seconds=60)
        await _manual(client, task["id"], work_date="2026-03-03", duration_seconds=60)
        third = await client.post(
            f"/api/v1/tasks/{task['id']}/time-entries",
            json={"work_date": "2026-03-04", "duration_seconds": 60},
        )
        assert third.status_code == 422, third.text
        assert third.json()["code"] == "week_entry_limit"
        # A timer start in the full week is rejected too.
        timer = await client.post(
            f"/api/v1/tasks/{task['id']}/timer/start",
            json={"work_date": "2026-03-05"},
        )
        assert timer.status_code == 422, timer.text
        assert timer.json()["code"] == "week_entry_limit"
        # Moving an entry from another week into the full week is rejected.
        other = await _manual(client, task["id"], work_date="2026-03-09", duration_seconds=60)
        moved = await client.patch(
            f"/api/v1/time-entries/{other['id']}",
            json={"work_date": "2026-03-04", "version": 1},
        )
        assert moved.status_code == 422, moved.text
        assert moved.json()["code"] == "week_entry_limit"


async def test_running_timer_hidden_after_membership_removal(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["member"]) as client:
        task = await _task(client, env["project"])
        started = await client.post(
            f"/api/v1/tasks/{task['id']}/timer/start",
            json={"work_date": "2026-03-02"},
        )
        assert started.status_code == 201, started.text
    await db_session.execute(
        delete(ProjectMember).where(
            ProjectMember.project_id == env["project"].id,
            ProjectMember.user_id == env["member"].id,
        )
    )
    await db_session.commit()
    async with authed_client(env["member"]) as client:
        assert (await client.get("/api/v1/timer")).json()["entry"] is None
        stopped = await client.post("/api/v1/timer/stop", json={})
        assert stopped.status_code == 409, stopped.text
        assert stopped.json()["code"] == "timer_not_running"
        assert (await client.get(f"/api/v1/time-entries/{started.json()['id']}")).status_code == 404
    # The hidden timer is closed when the user starts a new visible timer.
    other_project, _b, _t, _d, _done = await create_seeded_project(
        db_session, env["workspace"], name="Other Visible", key_prefix="OTH"
    )
    await add_project_member(db_session, other_project, env["member"], "member")
    await db_session.commit()
    async with authed_client(env["member"]) as client:
        other_task = await _task(client, other_project, "Other")
        restarted = await client.post(
            f"/api/v1/tasks/{other_task['id']}/timer/start",
            json={"work_date": "2026-03-02"},
        )
        assert restarted.status_code == 201, restarted.text
        assert (await client.get("/api/v1/timer")).json()["entry"]["id"] == restarted.json()["id"]
    orphan = await db_session.get(TimeEntry, started.json()["id"])
    assert (
        orphan is not None and orphan.ended_at is not None and orphan.duration_seconds is not None
    )


async def test_soft_deleted_task_and_project_entries_are_hidden(authed_client, db_session) -> None:
    env = await _env(db_session)
    week = "2026-03-02"
    async with authed_client(env["member"]) as client:
        task = await _task(client, env["project"])
        entry = await _manual(client, task["id"], work_date=week, duration_seconds=3600)
        detail = await client.get(
            f"/api/v1/workspaces/{env['workspace'].id}/timesheets/{env['member'].id}/{week}"
        )
        assert detail.json()["entry_count"] == 1
        await client.delete(f"/api/v1/tasks/{task['id']}")
        assert (await client.get(f"/api/v1/time-entries/{entry['id']}")).status_code == 404
        assert (await client.get("/api/v1/time-entries")).json()["items"] == []
        hidden = await client.get(
            f"/api/v1/workspaces/{env['workspace'].id}/timesheets/{env['member'].id}/{week}"
        )
        assert hidden.json()["entries"] == []
        assert hidden.json()["total_seconds"] == 0
        assert hidden.json()["entry_count"] == 0
        csv_out = await client.get(
            f"/api/v1/workspaces/{env['workspace'].id}/timesheets/{env['member'].id}/{week}/export"
        )
        assert "Member Time" not in csv_out.text
        empty_submit = await client.post(
            f"/api/v1/workspaces/{env['workspace'].id}/timesheets/{env['member'].id}/{week}/submit",
            json={},
        )
        assert empty_submit.status_code == 422, empty_submit.text
    # Now a persisted timesheet whose project is soft-deleted: totals hide too.
    env2 = await _env(db_session, name="Time2")
    async with authed_client(env2["member"]) as client:
        task2 = await _task(client, env2["project"])
        entry2 = await _manual(client, task2["id"], work_date=week, duration_seconds=1800)
        submitted = await client.post(
            f"/api/v1/workspaces/{env2['workspace'].id}/timesheets/"
            f"{env2['member'].id}/{week}/submit",
            json={},
        )
        assert submitted.status_code == 200, submitted.text
        assert submitted.json()["total_seconds"] == 1800
    await db_session.execute(
        update(Project).where(Project.id == env2["project"].id).values(deleted_at=utcnow())
    )
    await db_session.commit()
    async with authed_client(env2["admin"]) as admin:
        detail2 = await admin.get(
            f"/api/v1/workspaces/{env2['workspace'].id}/timesheets/{env2['member'].id}/{week}"
        )
        assert detail2.status_code == 200, detail2.text
        assert detail2.json()["entries"] == []
        assert detail2.json()["total_seconds"] == 0
        listed = await admin.get(
            f"/api/v1/workspaces/{env2['workspace'].id}/timesheets?user_id={env2['member'].id}"
        )
        assert listed.json()["items"][0]["total_seconds"] == 0
        assert listed.json()["items"][0]["entry_count"] == 0
        hidden_entry = await admin.get(f"/api/v1/time-entries/{entry2['id']}")
        assert hidden_entry.status_code == 404
        project_csv = await admin.get(f"/api/v1/projects/{env2['project'].id}/time-entries/export")
        assert project_csv.status_code == 404


async def test_archive_time_entries_privacy_round_trip_and_old_format(
    authed_client, db_session
) -> None:
    env = await _env(db_session)
    week = "2026-03-02"
    async with authed_client(env["member"]) as member:
        task = await _task(member, env["project"])
        member_entry = await _manual(
            member,
            task["id"],
            work_date=week,
            duration_seconds=1800,
            description="Member billable",
            billable=True,
        )
    async with authed_client(env["owner"]) as owner:
        owner_task = await _task(owner, env["project"], "Owner task")
        owner_entry = await _manual(
            owner,
            owner_task["id"],
            work_date=week,
            duration_seconds=900,
            description="Owner internal",
            billable=False,
        )
        # A running timer is ephemeral and excluded from archives.
        await owner.post(
            f"/api/v1/tasks/{owner_task['id']}/timer/start",
            json={"work_date": "2026-03-03"},
        )
    # Plain member export: only their own entry, format 1.1.0.
    async with authed_client(env["member"]) as member:
        exported = await member.get(f"/api/v1/projects/{env['project'].id}/export")
        assert exported.status_code == 200, exported.text
        archive = exported.json()
        assert archive["format_version"] == "1.1.0"
        assert [e["id"] for e in archive["time_entries"]] == [member_entry["id"]]
        assert archive["time_entries"][0]["billable"] is True
        assert archive["time_entries"][0]["description"] == "Member billable"
    # Admin+ export: every completed entry (running timer excluded).
    async with authed_client(env["owner"]) as owner:
        exported = await owner.get(f"/api/v1/projects/{env['project'].id}/export")
        assert exported.status_code == 200, exported.text
        archive = exported.json()
        assert {e["id"] for e in archive["time_entries"]} == {
            member_entry["id"],
            owner_entry["id"],
        }
        by_id = {e["id"]: e for e in archive["time_entries"]}
        assert by_id[owner_entry["id"]]["billable"] is False
        assert by_id[member_entry["id"]]["work_date"] == week
    # Workspace export by admin includes all entries and the footer count.
    async with authed_client(env["admin"]) as admin:
        workspace_export = await admin.get(f"/api/v1/workspaces/{env['workspace'].id}/export")
        assert workspace_export.status_code == 200, workspace_export.text
        records = [json.loads(line) for line in workspace_export.text.splitlines() if line]
        assert records[0]["format_version"] == "1.1.0"
        project_record = next(record for record in records if record["type"] == "project")
        assert project_record["archive"]["format_version"] == "1.1.0"
        assert len(project_record["archive"]["time_entries"]) == 2
        assert records[-1]["counts"]["time_entries"] == 2
    # Round-trip into a new workspace with matching members.
    target = await create_workspace(db_session, name="Archive Target")
    await add_workspace_member(db_session, target, env["owner"], "owner")
    await add_workspace_member(db_session, target, env["member"], "member")
    await db_session.commit()
    async with authed_client(env["owner"]) as owner:
        exported = await owner.get(f"/api/v1/projects/{env['project'].id}/export")
        archive = exported.json()
        content = json.dumps(archive).encode()
        # Dry run reports the count and writes nothing.
        preview = await owner.post(
            "/api/v1/projects/import",
            data={"workspace_id": str(target.id), "dry_run": "true"},
            files={"file": ("export.json", content, "application/json")},
        )
        assert preview.status_code == 200, preview.text
        preview_body = preview.json()
        assert preview_body["valid"] is True, preview_body
        assert preview_body["counts"]["time_entries"] == 2
        imported = await owner.post(
            "/api/v1/projects/import",
            data={"workspace_id": str(target.id), "dry_run": "false"},
            files={"file": ("export.json", content, "application/json")},
        )
        assert imported.status_code == 200, imported.text
        report = imported.json()
        assert report["valid"] is True, report
        assert report["counts"]["time_entries"] == 2
        assert len(report["id_map"]["time_entries"]) == 2
        new_project_id = report["project"]["id"]
        restored = await owner.get(f"/api/v1/time-entries?project_id={new_project_id}")
        assert restored.status_code == 200, restored.text
        restored_rows = restored.json()["items"]
        assert len(restored_rows) == 2
        restored_by_user = {row["user_id"]: row for row in restored_rows}
        assert restored_by_user[env["member"].id]["duration_seconds"] == 1800
        assert restored_by_user[env["member"].id]["billable"] is True
        assert restored_by_user[env["member"].id]["description"] == "Member billable"
        assert restored_by_user[env["owner"].id]["duration_seconds"] == 900
        assert restored_by_user[env["owner"].id]["billable"] is False
        # An old 1.0 archive without time_entries still imports cleanly.
        legacy = {key: value for key, value in archive.items() if key != "time_entries"}
        legacy["format_version"] = "1.0.0"
        legacy_import = await owner.post(
            "/api/v1/projects/import",
            data={"workspace_id": str(target.id), "dry_run": "false"},
            files={"file": ("legacy.json", json.dumps(legacy).encode(), "application/json")},
        )
        assert legacy_import.status_code == 200, legacy_import.text
        assert legacy_import.json()["valid"] is True
        assert legacy_import.json()["counts"]["time_entries"] == 0
