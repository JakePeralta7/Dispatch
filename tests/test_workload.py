"""Workload & capacity planning (E20): reports, capacities, authz and widget.

All report cases run over real HTTP against PostgreSQL with the
project-private visibility model in place. Estimates are raw integers in the
workspace-configured unit; capacities are weekly and prorated to bucket days.
"""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select, text

from app.auth.tokens import hash_token
from app.errors import AppError
from app.models import (
    ApiToken,
    Task,
    TaskAssignee,
    User,
    WorkloadCapacity,
    WorkloadSetting,
    WorkspaceMember,
)
from app.ordering import initial_key
from app.schemas.workload import WorkloadCapacityPut, WorkloadSettingPatch
from app.services import workload as workload_service
from app.services.workload import _date_buckets, _prorated_capacity, _resolve_range
from tests.api_helpers import (
    add_project_member,
    add_workspace_member,
    create_project,
    create_seeded_project,
    create_user,
    create_workspace,
)
from tests.auth_helpers import seed_setup_completed


async def _env(db_session, *, name: str = "Workload", second_project: bool = True):
    owner = await create_user(db_session, f"owner-{name.lower()}")
    admin = await create_user(db_session, f"admin-{name.lower()}")
    member = await create_user(db_session, f"member-{name.lower()}")
    viewer = await create_user(db_session, f"viewer-{name.lower()}")
    outsider = await create_user(db_session, f"outsider-{name.lower()}")
    loner = await create_user(db_session, f"loner-{name.lower()}")
    workspace = await create_workspace(db_session, name=name)
    for user, role in (
        (owner, "owner"),
        (admin, "admin"),
        (member, "member"),
        (viewer, "viewer"),
    ):
        await add_workspace_member(db_session, workspace, user, role)
    project, _board, todo, doing, done = await create_seeded_project(
        db_session, workspace, name=f"{name} A", key_prefix="WLA"
    )
    for user, role in (
        (owner, "owner"),
        (admin, "admin"),
        (member, "member"),
        (viewer, "viewer"),
        (loner, "member"),
    ):
        await add_project_member(db_session, project, user, role)
    other = other_todo = other_done = None
    if second_project:
        other, _ob, other_todo, _od, other_done = await create_seeded_project(
            db_session, workspace, name=f"{name} B", key_prefix="WLB"
        )
        await add_project_member(db_session, other, owner, "owner")
        await add_project_member(db_session, other, admin, "admin")
    return {
        "owner": owner,
        "admin": admin,
        "member": member,
        "viewer": viewer,
        "outsider": outsider,
        "loner": loner,
        "workspace": workspace,
        "project": project,
        "todo": todo,
        "doing": doing,
        "done": done,
        "other": other,
        "other_todo": other_todo,
        "other_done": other_done,
    }


def _next_monday() -> date:
    today = datetime.now(UTC).date()
    days = (7 - today.weekday()) % 7
    return today + timedelta(days=days or 7)


async def _task(client, project_id: int, title: str, **fields):
    fields.setdefault("title", title)
    response = await client.post(f"/api/v1/projects/{project_id}/tasks", json=fields)
    assert response.status_code == 201, response.text
    return response.json()


async def _workspace_workload(client, workspace_id: int, **params):
    response = await client.get(f"/api/v1/workspaces/{workspace_id}/workload", params=params)
    return response


async def _widget(
    client, dashboard_id: int, kind: str, config: dict | None = None, **extra
) -> dict:
    body = {"kind": kind, "config": config or {}, **extra}
    response = await client.post(f"/api/v1/dashboards/{dashboard_id}/widgets", json=body)
    assert response.status_code == 201, response.text
    return response.json()


async def _data(client, dashboard_id: int) -> dict:
    response = await client.get(f"/api/v1/dashboards/{dashboard_id}/data")
    assert response.status_code == 200, response.text
    return response.json()


async def _row(data: dict, user_id: int | None) -> dict:
    for row in data["rows"]:
        if row["user_id"] == user_id:
            return row
    raise AssertionError(f"row {user_id} missing from {[r['display_name'] for r in data['rows']]}")


# --- settings and capacities ----------------------------------------------------


async def test_workload_settings_defaults_update_and_authz(authed_client, db_session) -> None:
    env = await _env(db_session)
    workspace_id = env["workspace"].id
    async with authed_client(env["viewer"]) as client:
        settings = await client.get(f"/api/v1/workspaces/{workspace_id}/workload/settings")
        assert settings.status_code == 200, settings.text
        body = settings.json()
        assert body["workspace_id"] == workspace_id
        assert body["estimate_unit"] == "points"
        assert body["default_weekly_capacity"] == 40
        assert body["version"] == 1
        # Viewers may read but not edit settings.
        denied = await client.patch(
            f"/api/v1/workspaces/{workspace_id}/workload/settings",
            json={"estimate_unit": "hours"},
        )
        assert denied.status_code == 403, denied.text
    async with authed_client(env["member"]) as client:
        denied = await client.patch(
            f"/api/v1/workspaces/{workspace_id}/workload/settings",
            json={"default_weekly_capacity": 30},
        )
        assert denied.status_code == 403, denied.text
    async with authed_client(env["outsider"]) as client:
        assert (
            await client.get(f"/api/v1/workspaces/{workspace_id}/workload/settings")
        ).status_code == 404
        assert (
            await client.patch(
                f"/api/v1/workspaces/{workspace_id}/workload/settings",
                json={"default_weekly_capacity": 30},
            )
        ).status_code == 404

    async with authed_client(env["admin"]) as client:
        updated = await client.patch(
            f"/api/v1/workspaces/{workspace_id}/workload/settings",
            json={"estimate_unit": "hours", "default_weekly_capacity": 32, "version": 1},
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["estimate_unit"] == "hours"
        assert updated.json()["default_weekly_capacity"] == 32
        assert updated.json()["version"] == 2
        # A stale version is a 409, never a silent overwrite.
        stale = await client.patch(
            f"/api/v1/workspaces/{workspace_id}/workload/settings",
            json={"default_weekly_capacity": 10, "version": 1},
        )
        assert stale.status_code == 409, stale.text
        assert stale.json()["code"] == "version_conflict"
        # Same values are a no-op (version stays); no version also works.
        noop = await client.patch(
            f"/api/v1/workspaces/{workspace_id}/workload/settings",
            json={"estimate_unit": "hours", "version": 2},
        )
        assert noop.status_code == 200
        assert noop.json()["version"] == 2
        for bad in (
            {"estimate_unit": "days"},
            {"default_weekly_capacity": 0},
            {"default_weekly_capacity": 10001},
            {"estimate_unit": "hours", "version": 0},
        ):
            response = await client.patch(
                f"/api/v1/workspaces/{workspace_id}/workload/settings", json=bad
            )
            assert response.status_code == 422, (bad, response.text)
    row = await db_session.scalar(
        select(WorkloadSetting).where(WorkloadSetting.workspace_id == workspace_id)
    )
    assert row is not None
    assert row.estimate_unit == "hours" and row.default_weekly_capacity == 32
    assert row.version == 2


async def test_workload_capacities_crud_versions_and_authz(authed_client, db_session) -> None:
    env = await _env(db_session)
    workspace_id = env["workspace"].id
    member_id = env["member"].id
    async with authed_client(env["viewer"]) as client:
        listed = await client.get(f"/api/v1/workspaces/{workspace_id}/workload/capacities")
        assert listed.status_code == 200, listed.text
        items = listed.json()["items"]
        by_user = {item["user_id"]: item for item in items}
        assert member_id in by_user
        assert by_user[member_id]["weekly_capacity"] == 40
        assert by_user[member_id]["override_weekly_capacity"] is None
        assert by_user[member_id]["is_override"] is False
        assert by_user[member_id]["version"] is None
        denied = await client.put(
            f"/api/v1/workspaces/{workspace_id}/workload/capacities/{member_id}",
            json={"weekly_capacity": 24},
        )
        assert denied.status_code == 403

    async with authed_client(env["admin"]) as client:
        created = await client.put(
            f"/api/v1/workspaces/{workspace_id}/workload/capacities/{member_id}",
            json={"weekly_capacity": 24},
        )
        assert created.status_code == 200, created.text
        body = created.json()
        assert body["weekly_capacity"] == 24
        assert body["override_weekly_capacity"] == 24
        assert body["is_override"] is True
        assert body["version"] == 1
        assert body["display_name"] == env["member"].display_name

        # Setting the same value is a no-op and keeps the version.
        same = await client.put(
            f"/api/v1/workspaces/{workspace_id}/workload/capacities/{member_id}",
            json={"weekly_capacity": 24, "version": 1},
        )
        assert same.status_code == 200 and same.json()["version"] == 1

        updated = await client.put(
            f"/api/v1/workspaces/{workspace_id}/workload/capacities/{member_id}",
            json={"weekly_capacity": 26, "version": 1},
        )
        assert updated.status_code == 200
        assert updated.json()["weekly_capacity"] == 26 and updated.json()["version"] == 2
        stale = await client.put(
            f"/api/v1/workspaces/{workspace_id}/workload/capacities/{member_id}",
            json={"weekly_capacity": 12, "version": 1},
        )
        assert stale.status_code == 409 and stale.json()["code"] == "version_conflict"
        no_version = await client.put(
            f"/api/v1/workspaces/{workspace_id}/workload/capacities/{member_id}",
            json={"weekly_capacity": 28},
        )
        assert no_version.status_code == 200 and no_version.json()["version"] == 3

        # Changing the default adjusts inherit rows but not the override.
        await client.patch(
            f"/api/v1/workspaces/{workspace_id}/workload/settings",
            json={"default_weekly_capacity": 30, "version": 1},
        )
        listed = await client.get(f"/api/v1/workspaces/{workspace_id}/workload/capacities")
        by_user = {item["user_id"]: item for item in listed.json()["items"]}
        assert by_user[member_id]["weekly_capacity"] == 28
        assert by_user[env["viewer"].id]["weekly_capacity"] == 30
        assert by_user[env["viewer"].id]["is_override"] is False

        # A fresh override cannot be created with an expected version.
        conflict_create = await client.put(
            f"/api/v1/workspaces/{workspace_id}/workload/capacities/{env['viewer'].id}",
            json={"weekly_capacity": 18, "version": 1},
        )
        assert conflict_create.status_code == 409

        # Non-members (including project-only users) are a field validation error.
        for bad_user in (env["outsider"].id, env["loner"].id, 999999):
            response = await client.put(
                f"/api/v1/workspaces/{workspace_id}/workload/capacities/{bad_user}",
                json={"weekly_capacity": 10},
            )
            assert response.status_code == 422, response.text
        for bad in ({"weekly_capacity": 0}, {"weekly_capacity": 10001}):
            response = await client.put(
                f"/api/v1/workspaces/{workspace_id}/workload/capacities/{member_id}",
                json=bad,
            )
            assert response.status_code == 422, response.text

        cleared_stale = await client.delete(
            f"/api/v1/workspaces/{workspace_id}/workload/capacities/{member_id}",
            params={"version": 1},
        )
        assert cleared_stale.status_code == 409
        cleared = await client.delete(
            f"/api/v1/workspaces/{workspace_id}/workload/capacities/{member_id}",
            params={"version": 3},
        )
        assert cleared.status_code == 204, cleared.text
        # Idempotent second delete, and removing a default is a no-op.
        assert (
            await client.delete(
                f"/api/v1/workspaces/{workspace_id}/workload/capacities/{member_id}"
            )
        ).status_code == 204
        assert (
            await client.delete(
                f"/api/v1/workspaces/{workspace_id}/workload/capacities/{env['viewer'].id}"
            )
        ).status_code == 204
        listed = await client.get(f"/api/v1/workspaces/{workspace_id}/workload/capacities")
        by_user = {item["user_id"]: item for item in listed.json()["items"]}
        assert by_user[member_id]["weekly_capacity"] == 30
        assert by_user[member_id]["is_override"] is False

    remaining = (
        await db_session.scalars(
            select(WorkloadCapacity).where(WorkloadCapacity.workspace_id == workspace_id)
        )
    ).all()
    assert remaining == []
    async with authed_client(env["member"]) as client:
        assert (
            await client.delete(
                f"/api/v1/workspaces/{workspace_id}/workload/capacities/{member_id}"
            )
        ).status_code == 403


# --- aggregation, buckets and capacity ------------------------------------------


async def test_workload_aggregation_buckets_over_capacity_and_unassigned(
    authed_client, db_session
) -> None:
    env = await _env(db_session)
    workspace_id = env["workspace"].id
    project = env["project"]
    other = env["other"]
    start = _next_monday()
    week1 = start + timedelta(days=1)
    week2 = start + timedelta(days=8)
    range_end = start + timedelta(days=13)
    async with authed_client(env["owner"]) as client:
        # Settings: hours, default 40; member override 10, viewer override 5.
        assert (
            await client.patch(
                f"/api/v1/workspaces/{workspace_id}/workload/settings",
                json={"estimate_unit": "hours", "version": 1},
            )
        ).status_code == 200
        assert (
            await client.put(
                f"/api/v1/workspaces/{workspace_id}/workload/capacities/{env['member'].id}",
                json={"weekly_capacity": 10},
            )
        ).status_code == 200
        assert (
            await client.put(
                f"/api/v1/workspaces/{workspace_id}/workload/capacities/{env['viewer'].id}",
                json={"weekly_capacity": 5},
            )
        ).status_code == 200

        member_task = await _task(
            client,
            project.id,
            "member week1",
            assignees=[env["member"].id],
            estimate=8,
            due_date=week1.isoformat(),
            priority="high",
        )
        shared_task = await _task(
            client,
            project.id,
            "shared week2",
            assignees=[env["member"].id, env["viewer"].id],
            estimate=6,
            due_date=week2.isoformat(),
        )
        await _task(
            client,
            project.id,
            "viewer week1",
            assignees=[env["viewer"].id],
            estimate=5,
            due_date=start.isoformat(),
        )
        await _task(
            client,
            project.id,
            "unassigned week1",
            estimate=4,
            due_date=start.isoformat(),
        )
        await _task(
            client,
            project.id,
            "other project week1",
            assignees=[env["owner"].id],
            estimate=2,
            due_date=start.isoformat(),
        )
        await _task(
            client,
            project.id,
            "no due date",
            assignees=[env["member"].id],
            estimate=100,
        )
        await _task(
            client,
            project.id,
            "done task",
            assignees=[env["member"].id],
            estimate=100,
            due_date=week1.isoformat(),
            status_id=env["done"].id,
        )
        deleted = await _task(
            client,
            project.id,
            "deleted task",
            assignees=[env["member"].id],
            estimate=100,
            due_date=week1.isoformat(),
        )
        assert (await client.delete(f"/api/v1/tasks/{deleted['id']}")).status_code == 204
        # A subtask is excluded unless include_subtasks=true.
        await _task(
            client,
            project.id,
            "subtask week1",
            parent_task_id=member_task["id"],
            assignees=[env["member"].id],
            estimate=3,
            due_date=week1.isoformat(),
        )
        # Second project task (owner is visible to owner, assigned in other project).
        await client.post(
            f"/api/v1/projects/{other.id}/tasks",
            json={
                "title": "other project member",
                "assignees": [env["owner"].id],
                "estimate": 2,
                "due_date": start.isoformat(),
            },
        )

        response = await _workspace_workload(
            client,
            workspace_id,
            granularity="week",
            date_from=start.isoformat(),
            date_to=range_end.isoformat(),
            timezone="UTC",
        )
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["scope"] == "workspace"
        assert data["workspace_id"] == workspace_id
        assert data["project_id"] is None
        assert data["granularity"] == "week"
        assert data["date_from"] == start.isoformat()
        assert data["date_to"] == range_end.isoformat()
        assert data["estimate_unit"] == "hours"
        assert data["default_weekly_capacity"] == 40
        assert data["can_manage"] is True
        assert data["rows_truncated"] is False
        assert len(data["rows"][0]["buckets"]) == 2
        assert data["rows"][0]["buckets"][0]["start"] == start.isoformat()
        assert data["rows"][0]["buckets"][0]["end"] == (start + timedelta(days=6)).isoformat()
        assert data["rows"][0]["buckets"][1]["start"] == (start + timedelta(days=7)).isoformat()

        member_row = await _row(data, env["member"].id)
        assert member_row["weekly_capacity"] == 10
        assert member_row["capacity_total"] == 20
        assert member_row["estimate_total"] == 14
        assert member_row["open_tasks"] == 2
        assert member_row["over_capacity"] is False
        assert member_row["is_override"] is True
        assert member_row["buckets"][0]["estimate_total"] == 8
        assert member_row["buckets"][0]["capacity"] == 10
        assert member_row["buckets"][0]["over_capacity"] is False
        assert member_row["buckets"][1]["estimate_total"] == 6
        assert member_row["buckets"][1]["over_capacity"] is False
        assert [task["id"] for task in member_row["buckets"][0]["tasks"]] == [member_task["id"]]
        assert member_row["buckets"][0]["tasks"][0]["key"] == f"WLA-{member_task['task_number']}"

        viewer_row = await _row(data, env["viewer"].id)
        assert viewer_row["weekly_capacity"] == 5
        assert viewer_row["capacity_total"] == 10
        assert viewer_row["estimate_total"] == 11
        assert viewer_row["open_tasks"] == 2
        # Exactly at capacity is not over; 6 > 5 in week 2 is.
        assert viewer_row["buckets"][0]["capacity"] == 5
        assert viewer_row["buckets"][0]["estimate_total"] == 5
        assert viewer_row["buckets"][0]["over_capacity"] is False
        assert viewer_row["buckets"][1]["estimate_total"] == 6
        assert viewer_row["buckets"][1]["over_capacity"] is True
        assert viewer_row["over_capacity"] is True
        # Multi-assignee task appears in both people's task lists, and each
        # returned entry carries the task's full assignee set (the streamed
        # scan itself yields one row per assignee).
        assert [t["id"] for t in viewer_row["buckets"][1]["tasks"]] == [shared_task["id"]]
        assert shared_task["id"] in [t["id"] for t in member_row["buckets"][1]["tasks"]]
        assert set(viewer_row["buckets"][1]["tasks"][0]["assignee_ids"]) == {
            env["member"].id,
            env["viewer"].id,
        }

        unassigned = await _row(data, None)
        assert unassigned["display_name"] == "Unassigned"
        assert unassigned["weekly_capacity"] is None
        assert unassigned["capacity_total"] == 0
        assert unassigned["estimate_total"] == 4
        assert unassigned["over_capacity"] is False
        assert unassigned["buckets"][0]["capacity"] == 0
        assert unassigned["buckets"][0]["over_capacity"] is False
        # Unassigned is appended after the assigned rows.
        assert data["rows"][-1]["user_id"] is None
        # Owner has one task in each project: 2 + 2 = 4, weekly capacity 40.
        owner_row = await _row(data, env["owner"].id)
        assert owner_row["estimate_total"] == 4
        assert owner_row["over_capacity"] is False
        # Totals credit shared tasks per person: member 14 + viewer 11 + owner 4 + unassigned 4.
        assert data["estimate_total"] == 33
        assert data["open_tasks"] == 7

        # include_subtasks=true adds the 3-hour subtask to the member row.
        with_subtasks = (
            await _workspace_workload(
                client,
                workspace_id,
                granularity="week",
                date_from=start.isoformat(),
                date_to=range_end.isoformat(),
                include_subtasks="true",
            )
        ).json()
        member_with = await _row(with_subtasks, env["member"].id)
        assert member_with["buckets"][0]["estimate_total"] == 11
        assert member_with["estimate_total"] == 17

        # Dashboard widget gets the same capacity fields and over flag.
        dashboard = await client.post(
            f"/api/v1/workspaces/{workspace_id}/dashboards",
            json={
                "name": "Cap",
                "filters": {
                    "project_ids": [project.id],
                    "date_from": start.isoformat(),
                    "date_to": range_end.isoformat(),
                },
                "widgets": [{"kind": "workload"}],
            },
        )
        assert dashboard.status_code == 201, dashboard.text
        dash_data = await client.get(f"/api/v1/dashboards/{dashboard.json()['id']}/data")
        assert dash_data.status_code == 200, dash_data.text
        rows = {row["user_id"]: row for row in dash_data.json()["widgets"][0]["workload"]}
        assert rows[env["viewer"].id]["weekly_capacity"] == 5
        assert rows[env["viewer"].id]["capacity_total"] == 10
        assert rows[env["viewer"].id]["over_capacity"] is True
        assert rows[env["member"].id]["over_capacity"] is False
        assert rows[None]["weekly_capacity"] is None
        assert rows[None]["over_capacity"] is False


async def test_workload_filters_visibility_and_project_scope(authed_client, db_session) -> None:
    env = await _env(db_session)
    workspace_id = env["workspace"].id
    project, other = env["project"], env["other"]
    start = _next_monday()
    async with authed_client(env["owner"]) as client:
        await _task(
            client,
            project.id,
            "A member high",
            assignees=[env["member"].id],
            estimate=5,
            due_date=start.isoformat(),
            priority="high",
            status_id=env["doing"].id,
        )
        await _task(
            client,
            project.id,
            "A viewer low",
            assignees=[env["viewer"].id],
            estimate=2,
            due_date=start.isoformat(),
            priority="low",
        )
        await _task(client, project.id, "A unassigned", estimate=1, due_date=start.isoformat())

    # Member can only see project A (project-private; project B is hidden).
    async with authed_client(env["member"]) as client:
        response = await _workspace_workload(
            client,
            workspace_id,
            project_ids=[project.id, other.id],
            date_from=start.isoformat(),
            date_to=(start + timedelta(days=6)).isoformat(),
        )
        assert response.status_code == 200, response.text
        data = response.json()
        # Echo filters intersect visibility; project B never appears.
        assert data["filters"]["project_ids"] == [project.id]
        member_row = await _row(data, env["member"].id)
        assert member_row["estimate_total"] == 5
        assert data["can_manage"] is False
        # Project B workload is 404 for a non-member; A is readable.
        assert (await client.get(f"/api/v1/projects/{other.id}/workload")).status_code == 404
        project_response = await client.get(
            f"/api/v1/projects/{project.id}/workload",
            params={
                "date_from": start.isoformat(),
                "date_to": (start + timedelta(days=6)).isoformat(),
            },
        )
        assert project_response.status_code == 200, project_response.text
        pdata = project_response.json()
        assert pdata["scope"] == "project" and pdata["project_id"] == project.id
        assert pdata["can_manage"] is False
        assert (await _row(pdata, env["member"].id))["estimate_total"] == 5

        # Priority filter, status filter and assignee filter narrow rows/tasks.
        only_high = (
            await client.get(
                f"/api/v1/projects/{project.id}/workload",
                params={
                    "date_from": start.isoformat(),
                    "date_to": (start + timedelta(days=6)).isoformat(),
                    "priority": ["high"],
                },
            )
        ).json()
        assert (await _row(only_high, env["member"].id))["estimate_total"] == 5
        assert (await _row(only_high, env["viewer"].id))["estimate_total"] == 0
        assert all(row["user_id"] is not None for row in only_high["rows"])
        only_status = (
            await client.get(
                f"/api/v1/projects/{project.id}/workload",
                params={
                    "date_from": start.isoformat(),
                    "date_to": (start + timedelta(days=6)).isoformat(),
                    "status_ids": [env["todo"].id],
                },
            )
        ).json()
        assert (await _row(only_status, env["member"].id))["estimate_total"] == 0
        assert (await _row(only_status, env["viewer"].id))["estimate_total"] == 2
        only_assignee = (
            await client.get(
                f"/api/v1/projects/{project.id}/workload",
                params={
                    "date_from": start.isoformat(),
                    "date_to": (start + timedelta(days=6)).isoformat(),
                    "assignee_ids": [env["viewer"].id],
                },
            )
        ).json()
        assert [row["user_id"] for row in only_assignee["rows"]] == [env["viewer"].id]
        assert only_assignee["estimate_total"] == 2
        # include_unassigned=false drops the unassigned row (and its total).
        no_unassigned = (
            await client.get(
                f"/api/v1/projects/{project.id}/workload",
                params={
                    "date_from": start.isoformat(),
                    "date_to": (start + timedelta(days=6)).isoformat(),
                    "include_unassigned": "false",
                },
            )
        ).json()
        assert all(row["user_id"] is not None for row in no_unassigned["rows"])
        assert no_unassigned["estimate_total"] == 7

        # Pinning an invisible/foreign project id is silently filtered (no oracle).
        hidden_project = await create_project(
            db_session,
            await create_workspace(db_session, name="Foreign"),
            name="Foreign project",
            key_prefix="FOR",
        )
        invisible = await _workspace_workload(
            client,
            workspace_id,
            project_ids=[hidden_project.id, 999999],
            date_from=start.isoformat(),
            date_to=(start + timedelta(days=6)).isoformat(),
        )
        assert invisible.status_code == 200
        assert invisible.json()["filters"]["project_ids"] == []
        # Pinned ids are intersected with visibility; none survive, so the
        # report is empty (the pinned filter is not silently dropped).
        assert invisible.json()["estimate_total"] == 0

    async with authed_client(env["owner"]) as client:
        # Restricting workspace scope to project B returns only B's tasks (none here).
        scoped = await _workspace_workload(
            client,
            workspace_id,
            project_ids=[other.id],
            date_from=start.isoformat(),
            date_to=(start + timedelta(days=6)).isoformat(),
        )
        assert scoped.status_code == 200
        assert scoped.json()["filters"]["project_ids"] == [other.id]
        assert scoped.json()["estimate_total"] == 0

    # Project-only member (no workspace membership) can read project A workload,
    # cannot read workspace workload/settings/capacities, and is not assignable capacity.
    async with authed_client(env["loner"]) as client:
        assert (
            await client.get(
                f"/api/v1/projects/{project.id}/workload",
                params={
                    "date_from": start.isoformat(),
                    "date_to": (start + timedelta(days=6)).isoformat(),
                },
            )
        ).status_code == 200
        assert (await client.get(f"/api/v1/workspaces/{workspace_id}/workload")).status_code == 404
        assert (
            await client.get(f"/api/v1/workspaces/{workspace_id}/workload/settings")
        ).status_code == 404
        assert (
            await client.get(f"/api/v1/workspaces/{workspace_id}/workload/capacities")
        ).status_code == 404
        assert (await client.get(f"/api/v1/projects/{other.id}/workload")).status_code == 404

    async with authed_client(env["outsider"]) as client:
        assert (await client.get(f"/api/v1/projects/{project.id}/workload")).status_code == 404
        assert (await client.get(f"/api/v1/workspaces/{workspace_id}/workload")).status_code == 404


async def test_workload_range_validation_defaults_and_overdue(authed_client, db_session) -> None:
    env = await _env(db_session, second_project=False)
    workspace_id = env["workspace"].id
    project = env["project"]
    today = datetime.now(UTC).date()
    past = today - timedelta(days=10)
    async with authed_client(env["owner"]) as client:
        await _task(
            client,
            project.id,
            "overdue",
            assignees=[env["member"].id],
            estimate=3,
            due_date=past.isoformat(),
        )
        await _task(
            client,
            project.id,
            "today",
            assignees=[env["viewer"].id],
            estimate=2,
            due_date=today.isoformat(),
        )
        # Default week range is Monday..Sunday of the current week and includes today.
        default_week = await _workspace_workload(client, workspace_id)
        assert default_week.status_code == 200, default_week.text
        week_data = default_week.json()
        assert week_data["granularity"] == "week"
        current_monday = today - timedelta(days=today.weekday())
        assert week_data["date_from"] == current_monday.isoformat()
        assert week_data["date_to"] == (current_monday + timedelta(days=6)).isoformat()
        assert len(week_data["rows"][0]["buckets"]) == 1
        if past >= current_monday:
            member_row = await _row(week_data, env["member"].id)
            assert member_row["overdue_tasks"] == 1
        # Default month range is the current calendar month.
        default_month = await _workspace_workload(client, workspace_id, granularity="month")
        month_data = default_month.json()
        assert month_data["date_from"] == today.replace(day=1).isoformat()
        next_month = (today.replace(day=28) + timedelta(days=4)).replace(day=1)
        assert month_data["date_to"] == (next_month - timedelta(days=1)).isoformat()

        # Explicit range including the overdue task counts it as overdue; today's task is not.
        range_data = (
            await _workspace_workload(
                client,
                workspace_id,
                granularity="week",
                date_from=past.isoformat(),
                date_to=today.isoformat(),
            )
        ).json()
        member_row = await _row(range_data, env["member"].id)
        assert member_row["overdue_tasks"] == 1
        viewer_row = await _row(range_data, env["viewer"].id)
        assert viewer_row["overdue_tasks"] == 0

        # date_from only aligns the end to the natural bucket boundary.
        from_only = (
            await _workspace_workload(
                client,
                workspace_id,
                granularity="week",
                date_from=_next_monday().isoformat(),
            )
        ).json()
        assert from_only["date_from"] == _next_monday().isoformat()
        assert from_only["date_to"] == (_next_monday() + timedelta(days=6)).isoformat()
        # date_to only aligns the start to the natural bucket boundary.
        to_only = (
            await _workspace_workload(
                client,
                workspace_id,
                granularity="week",
                date_to=_next_monday().isoformat(),
            )
        ).json()
        assert to_only["date_from"] == _next_monday().isoformat()
        assert to_only["date_to"] == _next_monday().isoformat()

        start = _next_monday()
        bad_params = (
            {"date_from": start.isoformat(), "date_to": (start - timedelta(days=1)).isoformat()},
            {"date_from": start.isoformat(), "date_to": (start + timedelta(days=367)).isoformat()},
            {"date_from": "9999-12-30", "date_to": "9999-12-31"},
            {"date_to": "9999-12-31"},
            {"timezone": "Not/AZone"},
            {"assignee_ids": [0]},
            {"assignee_ids": list(range(1, 202))},
            {"project_ids": list(range(1, 52))},
            {"granularity": "quarter"},
        )
        for params in bad_params:
            response = await _workspace_workload(client, workspace_id, **params)
            assert response.status_code == 422, (params, response.text)
        invalid_tz = await _workspace_workload(client, workspace_id, timezone="Nope/Nope")
        assert invalid_tz.status_code == 422
        assert invalid_tz.json()["code"] == "validation_error"
        assert (await client.get("/api/v1/projects/999999/workload")).status_code == 404


async def test_workload_reassign_uses_versioned_task_patch(authed_client, db_session) -> None:
    env = await _env(db_session, second_project=False)
    workspace_id = env["workspace"].id
    start = _next_monday()
    async with authed_client(env["owner"]) as client:
        task = await _task(
            client,
            env["project"].id,
            "to reassign",
            assignees=[env["member"].id],
            estimate=5,
            due_date=start.isoformat(),
        )
        data = (
            await _workspace_workload(
                client,
                workspace_id,
                date_from=start.isoformat(),
                date_to=(start + timedelta(days=6)).isoformat(),
            )
        ).json()
        member_row = await _row(data, env["member"].id)
        entry = member_row["buckets"][0]["tasks"][0]
        assert entry["id"] == task["id"]
        assert entry["version"] == task["version"]
        assert entry["assignee_ids"] == [env["member"].id]
        # Reassign with the reported version to the viewer.
        patched = await client.patch(
            f"/api/v1/tasks/{task['id']}",
            json={"assignees": [env["viewer"].id], "version": entry["version"]},
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["version"] == task["version"] + 1
        after = (
            await _workspace_workload(
                client,
                workspace_id,
                date_from=start.isoformat(),
                date_to=(start + timedelta(days=6)).isoformat(),
            )
        ).json()
        assert (await _row(after, env["member"].id))["estimate_total"] == 0
        assert (await _row(after, env["viewer"].id))["estimate_total"] == 5
        # A stale workload snapshot conflicts instead of overwriting.
        stale = await client.patch(
            f"/api/v1/tasks/{task['id']}",
            json={"assignees": [env["member"].id], "version": entry["version"]},
        )
        assert stale.status_code == 409
        assert stale.json()["code"] == "version_conflict"


# --- pure helpers and model constraints -----------------------------------------


def test_workload_bucket_helpers() -> None:
    zone = ZoneInfo("UTC")
    assert _resolve_range(date(2026, 1, 7), date(2026, 1, 14), "week", zone) == (
        date(2026, 1, 7),
        date(2026, 1, 14),
    )
    assert _resolve_range(date(2026, 1, 7), None, "week", zone) == (
        date(2026, 1, 7),
        date(2026, 1, 11),
    )
    assert _resolve_range(None, date(2026, 2, 3), "month", zone) == (
        date(2026, 2, 1),
        date(2026, 2, 3),
    )
    assert _date_buckets(date(2026, 1, 29), date(2026, 2, 3), "week") == [
        (date(2026, 1, 29), date(2026, 2, 1)),
        (date(2026, 2, 2), date(2026, 2, 3)),
    ]
    assert _date_buckets(date(2026, 1, 31), date(2026, 2, 1), "month") == [
        (date(2026, 1, 31), date(2026, 1, 31)),
        (date(2026, 2, 1), date(2026, 2, 1)),
    ]
    # Capacity is prorated by covered days, rounded, minimum one.
    assert _prorated_capacity(40, date(2026, 1, 5), date(2026, 1, 11)) == 40
    assert _prorated_capacity(40, date(2026, 1, 5), date(2026, 1, 5)) == 6
    assert _prorated_capacity(1, date(2026, 1, 5), date(2026, 1, 5)) == 1


async def test_workload_models_defaults(db_session) -> None:
    from app.models import Workspace

    workspace = Workspace(name="Model", slug="model-ws")
    db_session.add(workspace)
    await db_session.flush()
    setting = WorkloadSetting(workspace_id=workspace.id)
    db_session.add(setting)
    await db_session.commit()
    await db_session.refresh(setting)
    assert setting.estimate_unit == "points"
    assert setting.default_weekly_capacity == 40
    assert setting.version == 1


async def test_workload_rows_and_task_lists_are_bounded(authed_client, db_session) -> None:
    env = await _env(db_session, second_project=False)
    workspace_id = env["workspace"].id
    project = env["project"]
    start = _next_monday()
    # 201 extra workspace members push the row list past MAX_WORKLOAD_ASSIGNEES.
    users = [User(username=f"cap-{index}", display_name=f"Cap {index:03d}") for index in range(201)]
    db_session.add_all(users)
    await db_session.flush()
    db_session.add_all(
        [
            WorkspaceMember(workspace_id=workspace_id, user_id=user.id, role="viewer")
            for user in users
        ]
    )
    # 101 tasks assigned to one member in one bucket exceed MAX_WORKLOAD_TASKS_PER_BUCKET.
    tasks = [
        Task(
            project_id=project.id,
            workspace_id=workspace_id,
            status_id=env["todo"].id,
            task_number=1000 + index,
            title=f"Bounded {index}",
            creator_id=env["owner"].id,
            priority="none",
            due_date=start,
            estimate=1,
            position_key=initial_key(),
        )
        for index in range(101)
    ]
    db_session.add_all(tasks)
    await db_session.flush()
    db_session.add_all(
        [TaskAssignee(task_id=task.id, user_id=env["member"].id, is_primary=True) for task in tasks]
    )
    await db_session.commit()
    async with authed_client(env["owner"]) as client:
        response = await _workspace_workload(
            client,
            workspace_id,
            date_from=start.isoformat(),
            date_to=(start + timedelta(days=6)).isoformat(),
        )
        assert response.status_code == 200, response.text
        data = response.json()
        assert len(data["rows"]) == 200
        assert data["rows_truncated"] is True
        # Totals stay accurate beyond the cap (every member row has zero load).
        member_row = await _row(data, env["member"].id)
        bucket = member_row["buckets"][0]
        assert bucket["tasks_total"] == 101
        assert len(bucket["tasks"]) == 100
        assert bucket["tasks_truncated"] is True
        assert member_row["estimate_total"] == 101
        assert member_row["over_capacity"] is True


# --- concurrency, bounds and remaining gaps -------------------------------------


async def _wait_for_lock(session_factory, table: str, max_wait: float = 15.0) -> None:
    """Wait until some backend is blocked on *table* (a real, observed race)."""
    deadline = time.monotonic() + max_wait
    while time.monotonic() < deadline:
        async with session_factory() as probe:
            waiting = await probe.scalar(
                text(
                    "SELECT count(*) FROM pg_stat_activity "
                    "WHERE wait_event_type = 'Lock' AND state = 'active' "
                    "AND query ILIKE :pattern"
                ),
                {"pattern": f"%{table}%"},
            )
        if waiting:
            return
        await asyncio.sleep(0.02)
    raise AssertionError(f"no statement waited on {table}")


async def test_concurrent_first_settings_write_is_one_success_one_409(
    authed_client, db_session
) -> None:
    """Two concurrent first writes never produce a duplicate-key 500."""
    env = await _env(db_session)
    workspace_id = env["workspace"].id
    async with authed_client(env["admin"]) as client:
        first, second = await asyncio.gather(
            client.patch(
                f"/api/v1/workspaces/{workspace_id}/workload/settings",
                json={"estimate_unit": "hours", "version": 1},
            ),
            client.patch(
                f"/api/v1/workspaces/{workspace_id}/workload/settings",
                json={"default_weekly_capacity": 25, "version": 1},
            ),
        )
    assert sorted((first.status_code, second.status_code)) == [200, 409]
    loser = first if first.status_code == 409 else second
    assert loser.json()["code"] == "version_conflict"
    winner = first if first.status_code == 200 else second
    assert winner.json()["version"] == 2
    row = await db_session.scalar(
        select(WorkloadSetting).where(WorkloadSetting.workspace_id == workspace_id)
    )
    assert row is not None and row.version == 2


async def test_blocked_first_settings_insert_conflicts_instead_of_500(
    session_factory, db_session
) -> None:
    """The exact race window: a concurrent uncommitted first insert.

    The holder keeps an uncommitted `workload_setting` row, so the service's
    insert blocks on the unique index (a missing row cannot be locked). On the
    holder's commit the ON CONFLICT branch must fail its version predicate and
    answer 409 with the current version - the old code raised IntegrityError.
    """
    env = await _env(db_session)
    workspace_id = env["workspace"].id
    holder = session_factory()
    writer = session_factory()
    try:
        holder.add(
            WorkloadSetting(
                workspace_id=workspace_id,
                estimate_unit="hours",
                default_weekly_capacity=12,
                version=2,
            )
        )
        await holder.flush()
        task = asyncio.create_task(
            workload_service.update_workload_settings(
                writer,
                env["admin"],
                workspace_id,
                WorkloadSettingPatch(estimate_unit="hours", default_weekly_capacity=30, version=1),
            )
        )
        await _wait_for_lock(session_factory, "workload_setting")
        await holder.commit()
        with pytest.raises(AppError) as caught:
            await task
        assert caught.value.status == 409
        assert caught.value.code == "version_conflict"
        assert "current version 2" in caught.value.message
    finally:
        await holder.close()
        await writer.close()
    stored = await db_session.scalar(
        select(WorkloadSetting).where(WorkloadSetting.workspace_id == workspace_id)
    )
    assert stored is not None
    # The blocked writer changed nothing: no lost update.
    assert (stored.default_weekly_capacity, stored.version) == (12, 2)


async def test_blocked_first_capacity_insert_conflicts_instead_of_500(
    session_factory, db_session
) -> None:
    env = await _env(db_session)
    workspace_id, member_id = env["workspace"].id, env["member"].id
    holder = session_factory()
    writer = session_factory()
    try:
        holder.add(
            WorkloadCapacity(workspace_id=workspace_id, user_id=member_id, weekly_capacity=20)
        )
        await holder.flush()
        task = asyncio.create_task(
            workload_service.set_workload_capacity(
                writer,
                env["admin"],
                workspace_id,
                member_id,
                WorkloadCapacityPut(weekly_capacity=30),
            )
        )
        await _wait_for_lock(session_factory, "workload_capacity")
        await holder.commit()
        with pytest.raises(AppError) as caught:
            await task
        assert caught.value.status == 409
        assert caught.value.code == "version_conflict"
    finally:
        await holder.close()
        await writer.close()
    stored = await db_session.scalar(
        select(WorkloadCapacity).where(
            WorkloadCapacity.workspace_id == workspace_id,
            WorkloadCapacity.user_id == member_id,
        )
    )
    assert stored is not None
    assert (stored.weekly_capacity, stored.version) == (20, 1)


async def test_concurrent_capacity_update_is_one_success_one_409(authed_client, db_session) -> None:
    env = await _env(db_session)
    workspace_id, member_id = env["workspace"].id, env["member"].id
    async with authed_client(env["admin"]) as client:
        created = await client.put(
            f"/api/v1/workspaces/{workspace_id}/workload/capacities/{member_id}",
            json={"weekly_capacity": 10},
        )
        assert created.status_code == 200, created.text
        first, second = await asyncio.gather(
            client.put(
                f"/api/v1/workspaces/{workspace_id}/workload/capacities/{member_id}",
                json={"weekly_capacity": 22, "version": 1},
            ),
            client.put(
                f"/api/v1/workspaces/{workspace_id}/workload/capacities/{member_id}",
                json={"weekly_capacity": 33, "version": 1},
            ),
        )
    assert sorted((first.status_code, second.status_code)) == [200, 409]
    winner = first if first.status_code == 200 else second
    stored = await db_session.scalar(
        select(WorkloadCapacity).where(
            WorkloadCapacity.workspace_id == workspace_id,
            WorkloadCapacity.user_id == member_id,
        )
    )
    await db_session.refresh(stored)
    # No lost update: the stored value is exactly the winner's.
    assert stored.weekly_capacity == winner.json()["weekly_capacity"]
    assert stored.version == 2


async def test_workload_month_granularity_over_http(authed_client, db_session) -> None:
    env = await _env(db_session, second_project=False)
    async with authed_client(env["owner"]) as client:
        for title, due, estimate in (
            ("jan", "2026-01-15", 2),
            ("feb", "2026-02-20", 3),
            ("mar", "2026-03-01", 4),
        ):
            await _task(
                client,
                env["project"].id,
                title,
                assignees=[env["member"].id],
                estimate=estimate,
                due_date=due,
            )
        response = await _workspace_workload(
            client,
            env["workspace"].id,
            granularity="month",
            date_from="2026-01-10",
            date_to="2026-03-05",
        )
        assert response.status_code == 200, response.text
        data = response.json()
        row = await _row(data, env["member"].id)
        assert [(b["start"], b["end"]) for b in row["buckets"]] == [
            ("2026-01-10", "2026-01-31"),
            ("2026-02-01", "2026-02-28"),
            ("2026-03-01", "2026-03-05"),
        ]
        assert [b["estimate_total"] for b in row["buckets"]] == [2, 3, 4]
        # Capacity prorates per clipped month segment against the 40 default.
        assert [b["capacity"] for b in row["buckets"]] == [
            max(1, round(40 * 22 / 7)),
            max(1, round(40 * 28 / 7)),
            max(1, round(40 * 5 / 7)),
        ]


async def test_workload_timezone_today_drives_range_and_overdue(authed_client, db_session) -> None:
    """Two zones 26h apart always disagree on the date; each drives its own range."""
    for index, tz in enumerate(("Pacific/Kiritimati", "Etc/GMT+12")):
        # Isolate each zone in its own workspace so the two cases' due tasks can
        # never be counted together when their local week Mondays coincide.
        env = await _env(db_session, name=f"Tz{index}", second_project=False)
        async with authed_client(env["owner"]) as client:
            today = datetime.now(ZoneInfo(tz)).date()
            monday = today - timedelta(days=today.weekday())
            await _task(
                client,
                env["project"].id,
                f"due {tz}",
                assignees=[env["member"].id],
                estimate=1,
                due_date=monday.isoformat(),
            )
            data = (await _workspace_workload(client, env["workspace"].id, timezone=tz)).json()
            if datetime.now(ZoneInfo(tz)).date() != today:
                continue  # crossed local midnight during the request
            assert data["date_from"] == monday.isoformat()
            assert data["date_to"] == (monday + timedelta(days=6)).isoformat()
            assert data["filters"]["timezone"] == tz
            row = await _row(data, env["member"].id)
            assert row["buckets"][0]["overdue_tasks"] == (1 if today > monday else 0)


async def test_read_only_token_cannot_write_workload(
    client, override_get_session, db_session
) -> None:
    env = await _env(db_session)
    workspace_id, member_id = env["workspace"].id, env["member"].id
    plaintext = "dsp-workload-read-only-token-0000"
    db_session.add(
        ApiToken(
            user_id=env["owner"].id,
            name="workload-read",
            token_hash=hash_token(plaintext),
            scopes=["read"],
        )
    )
    await db_session.commit()
    await seed_setup_completed(db_session)
    headers = {"Authorization": f"Bearer {plaintext}"}
    read = await client.get(f"/api/v1/workspaces/{workspace_id}/workload/settings", headers=headers)
    assert read.status_code == 200, read.text
    assert (
        await client.get(f"/api/v1/workspaces/{workspace_id}/workload", headers=headers)
    ).status_code == 200
    for response in (
        await client.patch(
            f"/api/v1/workspaces/{workspace_id}/workload/settings",
            json={"default_weekly_capacity": 20},
            headers=headers,
        ),
        await client.put(
            f"/api/v1/workspaces/{workspace_id}/workload/capacities/{member_id}",
            json={"weekly_capacity": 5},
            headers=headers,
        ),
    ):
        assert response.status_code == 403, response.text
        assert response.json()["code"] == "insufficient_scope"


async def test_global_task_budget_bounds_the_payload(
    monkeypatch, authed_client, db_session
) -> None:
    env = await _env(db_session, second_project=False)
    start = _next_monday()
    monkeypatch.setattr(workload_service, "MAX_WORKLOAD_TASKS", 2)
    async with authed_client(env["owner"]) as client:
        for index in range(3):
            await _task(
                client,
                env["project"].id,
                f"budget {index}",
                assignees=[env["member"].id],
                estimate=1,
                due_date=(start + timedelta(days=index)).isoformat(),
            )
        data = (
            await _workspace_workload(
                client,
                env["workspace"].id,
                date_from=start.isoformat(),
                date_to=(start + timedelta(days=6)).isoformat(),
            )
        ).json()
        row = await _row(data, env["member"].id)
        bucket = row["buckets"][0]
        assert bucket["tasks_total"] == 3
        assert len(bucket["tasks"]) == 2
        assert bucket["tasks_truncated"] is True
        # Counts and estimates stay exact despite the payload cap.
        assert row["estimate_total"] == 3
        assert row["open_tasks"] == 3


async def test_dashboard_workload_capacity_needs_a_pinned_range_and_csv(
    authed_client, db_session
) -> None:
    env = await _env(db_session, second_project=False)
    async with authed_client(env["owner"]) as client:
        await _task(
            client,
            env["project"].id,
            "est",
            assignees=[env["member"].id],
            estimate=100,
            due_date="2026-01-05",
        )
        dashboard = (
            await client.post(
                f"/api/v1/workspaces/{env['workspace'].id}/dashboards",
                json={"name": "Cap report"},
            )
        ).json()
        widget = await _widget(client, dashboard["id"], "workload")
        data = await _data(client, dashboard["id"])
        rows = {item["user_id"]: item for item in data["widgets"][0]["workload"]}
        assert env["member"].id in rows, rows
        row = rows[env["member"].id]
        # No pinned range: the estimate covers the whole backlog, so a
        # one-week capacity comparison would be meaningless.
        assert row["weekly_capacity"] == 40
        assert row["capacity_total"] is None
        assert row["over_capacity"] is False
        export = await client.get(
            f"/api/v1/dashboards/{dashboard['id']}/widgets/{widget['id']}/export"
        )
        assert export.status_code == 200, export.text
        header = export.text.splitlines()[0]
        assert "Capacity total" in header and "Over capacity" in header
        # A pinned range restores the prorated capacity and the flag.
        pinned = await client.patch(
            f"/api/v1/dashboards/{dashboard['id']}",
            json={"filters": {"date_from": "2026-01-01", "date_to": "2026-01-14"}},
        )
        assert pinned.status_code == 200, pinned.text
        data = await _data(client, dashboard["id"])
        rows = {item["user_id"]: item for item in data["widgets"][0]["workload"]}
        assert rows[env["member"].id]["capacity_total"] == max(1, round(40 * 14 / 7))
        assert rows[env["member"].id]["over_capacity"] is True
