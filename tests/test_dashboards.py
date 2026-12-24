"""Dashboards (EAB-96): CRUD, sharing, widgets, aggregates, exports, budget.

Every aggregate test runs over real HTTP with the project-private visibility
model in place: counts are checked against known tasks, cross-project
dashboards must drop invisible projects, and soft-deleted tasks never count.
The query-budget and performance tests pin the aggregate cost contract
documented in docs/dashboards.md.
"""

from __future__ import annotations

import time
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import event, select, text, update
from sqlalchemy.exc import DBAPIError

from app.models import CustomField, DashboardDefault, ProjectCustomField, Task
from app.ordering import initial_key
from app.services.dashboards import _day_start
from tests.api_helpers import (
    add_project_member,
    add_workspace_member,
    create_project,
    create_seeded_project,
    create_user,
    create_workspace,
    error_identity,
)


async def _env(db_session, *, name: str = "Dash", second_project: bool = True):
    """Workspace + members + one or two seeded projects + one custom field."""
    owner = await create_user(db_session, f"owner-{name.lower()}")
    admin = await create_user(db_session, f"admin-{name.lower()}")
    member = await create_user(db_session, f"member-{name.lower()}")
    viewer = await create_user(db_session, f"viewer-{name.lower()}")
    outsider = await create_user(db_session, f"outsider-{name.lower()}")
    workspace = await create_workspace(db_session, name=name)
    for user, role in (
        (owner, "owner"),
        (admin, "admin"),
        (member, "member"),
        (viewer, "viewer"),
    ):
        await add_workspace_member(db_session, workspace, user, role)
    project, board, todo, doing, done = await create_seeded_project(
        db_session, workspace, name=f"{name} A", key_prefix="DSP"
    )
    for user, role in (
        (owner, "owner"),
        (admin, "admin"),
        (member, "member"),
        (viewer, "viewer"),
    ):
        await add_project_member(db_session, project, user, role)
    other = other_todo = other_done = None
    if second_project:
        other, _ob, other_todo, _od, other_done = await create_seeded_project(
            db_session, workspace, name=f"{name} B", key_prefix="WEB"
        )
        await add_project_member(db_session, other, owner, "owner")
        await add_project_member(db_session, other, admin, "admin")
    field = CustomField(
        workspace_id=workspace.id,
        name=f"{name} Severity",
        field_type="single_select",
        options=[
            {"id": "low", "label": "Low", "color": None},
            {"id": "high", "label": "High", "color": None},
        ],
    )
    db_session.add(field)
    await db_session.flush()
    db_session.add(
        ProjectCustomField(project_id=project.id, field_id=field.id, position_key=initial_key())
    )
    await db_session.commit()
    return {
        "owner": owner,
        "admin": admin,
        "member": member,
        "viewer": viewer,
        "outsider": outsider,
        "workspace": workspace,
        "project": project,
        "todo": todo,
        "doing": doing,
        "done": done,
        "other": other,
        "other_todo": other_todo,
        "other_done": other_done,
        "field": field,
    }


async def _create_dashboard(client, workspace_id: int, **overrides) -> dict:
    body = {"name": "Report", **overrides}
    response = await client.post(f"/api/v1/workspaces/{workspace_id}/dashboards", json=body)
    assert response.status_code == 201, response.text
    return response.json()


async def _task(client, project, title: str, **fields) -> dict:
    fields.setdefault("title", title)
    response = await client.post(f"/api/v1/projects/{project.id}/tasks", json=fields)
    assert response.status_code == 201, response.text
    return response.json()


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


def _widget_by_title(data: dict, title: str) -> dict:
    matches = [widget for widget in data["widgets"] if widget["title"] == title]
    assert len(matches) == 1, [widget["title"] for widget in data["widgets"]]
    return matches[0]


def _bucket_counts(widget: dict) -> dict[str, int]:
    return {bucket["label"]: bucket["count"] for bucket in widget["buckets"]}


# --- CRUD, defaults and validation ---------------------------------------------


async def test_dashboard_crud_defaults_versions_and_default(authed_client, db_session) -> None:
    env = await _env(db_session)
    workspace_id = env["workspace"].id
    async with authed_client(env["owner"]) as client:
        created = await _create_dashboard(client, workspace_id)
        assert created["filters"] == {
            "project_ids": [],
            "status_ids": [],
            "assignee_ids": [],
            "priority": [],
            "date_from": None,
            "date_to": None,
            "include_subtasks": False,
            "timezone": "UTC",
        }
        assert created["sharing"] == "private"
        assert created["widgets"] == [] and created["widget_count"] == 0
        assert created["version"] == 1 and created["is_default"] is False
        assert created["owner_id"] == env["owner"].id

        listed = await client.get(f"/api/v1/workspaces/{workspace_id}/dashboards")
        assert listed.status_code == 200, listed.text
        assert [row["id"] for row in listed.json()["items"]] == [created["id"]]

        patched = await client.patch(
            f"/api/v1/dashboards/{created['id']}",
            json={
                "name": "Renamed",
                "filters": {"project_ids": [env["project"].id], "timezone": "Europe/Berlin"},
                "version": 1,
            },
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["version"] == 2
        assert patched.json()["filters"]["project_ids"] == [env["project"].id]
        stale = await client.patch(
            f"/api/v1/dashboards/{created['id']}", json={"name": "Stale", "version": 1}
        )
        assert stale.status_code == 409, stale.text
        assert stale.json()["code"] == "version_conflict"

        # Leaving project sharing clears its project scope automatically.
        shared = await _create_dashboard(
            client, workspace_id, name="Shared", sharing="project", project_id=env["project"].id
        )
        unshared = await client.patch(
            f"/api/v1/dashboards/{shared['id']}", json={"sharing": "private"}
        )
        assert unshared.status_code == 200, unshared.text
        assert unshared.json()["sharing"] == "private"
        assert unshared.json()["project_id"] is None
        # ...but an explicit conflicting project id is still a 422.
        conflict = await client.patch(
            f"/api/v1/dashboards/{shared['id']}",
            json={"sharing": "private", "project_id": env["project"].id},
        )
        assert conflict.status_code == 422, conflict.text
        made_default = await client.put(f"/api/v1/dashboards/{created['id']}/default")
        assert made_default.status_code == 200, made_default.text
        assert made_default.json()["is_default"] is True
        cleared = await client.delete(f"/api/v1/dashboards/{created['id']}/default")
        assert cleared.status_code == 204

    async with authed_client(env["member"]) as member:
        # A member cannot even see the owner's private dashboard, default included.
        assert (await member.get(f"/api/v1/dashboards/{created['id']}")).status_code == 404

    async with authed_client(env["owner"]) as client:
        deleted = await client.delete(f"/api/v1/dashboards/{created['id']}")
        assert deleted.status_code == 204
        assert (await client.get(f"/api/v1/dashboards/{created['id']}")).status_code == 404


async def test_dashboard_filter_and_config_validation(authed_client, db_session) -> None:
    env = await _env(db_session)
    workspace_id = env["workspace"].id
    other_workspace = await create_workspace(db_session, name="Elsewhere")
    hidden = await create_project(db_session, other_workspace, name="Hidden", key_prefix="HID")
    async with authed_client(env["owner"]) as client:
        created = await _create_dashboard(client, workspace_id)
        dashboard_id = created["id"]
        bad_bodies = (
            {"filters": {"timezone": "Not/AZone"}},
            {"filters": {"date_from": "2026-01-02", "date_to": "2026-01-01"}},
            {"filters": {"project_ids": [999999]}},
            {"filters": {"project_ids": [hidden.id]}},
            {"sharing": "project"},
            {"project_id": env["project"].id},
        )
        for bad in bad_bodies:
            response = await client.post(
                f"/api/v1/workspaces/{workspace_id}/dashboards",
                json={"name": "Bad", **bad},
            )
            assert response.status_code == 422, (bad, response.text)
        # Missing and invisible projects are the same 422 identity.
        missing = await client.post(
            f"/api/v1/workspaces/{workspace_id}/dashboards",
            json={"name": "Bad", "filters": {"project_ids": [999999]}},
        )
        invisible = await client.post(
            f"/api/v1/workspaces/{workspace_id}/dashboards",
            json={"name": "Bad", "filters": {"project_ids": [hidden.id]}},
        )
        assert error_identity(missing.json()) == error_identity(invisible.json())

        for bad in (
            {"kind": "count", "config": {"group_by": "nope"}},
            {"kind": "count", "config": {"group_by": "custom_field"}},
            {"kind": "count", "config": {"group_by": "status", "field_id": 1}},
            {"kind": "count", "config": {"group_by": "status", "extra": 1}},
            {"kind": "completion", "config": {"interval": "year"}},
            {"kind": "completion", "config": {"window_days": 0}},
            {"kind": "overdue", "config": {"mode": "later"}},
            {"kind": "overdue", "config": {"limit": 51}},
            {"kind": "workload", "config": {"include_estimate": "yes"}},
        ):
            response = await client.post(f"/api/v1/dashboards/{dashboard_id}/widgets", json=bad)
            assert response.status_code == 422, (bad, response.text)
        # A field from another workspace reads as missing.
        foreign_field = CustomField(
            workspace_id=other_workspace.id, name="Foreign", field_type="text"
        )
        db_session.add(foreign_field)
        await db_session.commit()
        response = await client.post(
            f"/api/v1/dashboards/{dashboard_id}/widgets",
            json={
                "kind": "count",
                "config": {"group_by": "custom_field", "field_id": foreign_field.id},
            },
        )
        assert response.status_code == 422, response.text


# --- sharing and permissions ----------------------------------------------------


async def test_dashboard_sharing_reads_and_writes(authed_client, db_session) -> None:
    env = await _env(db_session)
    workspace_id = env["workspace"].id
    async with authed_client(env["owner"]) as client:
        private = await _create_dashboard(client, workspace_id, name="Private")
        project_shared = await _create_dashboard(
            client,
            workspace_id,
            name="Project shared",
            sharing="project",
            project_id=env["project"].id,
        )
        workspace_shared = await _create_dashboard(
            client, workspace_id, name="Workspace shared", sharing="workspace"
        )
    async with authed_client(env["member"]) as member:
        assert (await member.get(f"/api/v1/dashboards/{private['id']}")).status_code == 404
        assert (await member.get(f"/api/v1/dashboards/{project_shared['id']}")).status_code == 200
        assert (await member.get(f"/api/v1/dashboards/{workspace_shared['id']}")).status_code == 200
        listed = await member.get(f"/api/v1/workspaces/{workspace_id}/dashboards")
        assert {row["id"] for row in listed.json()["items"]} == {
            project_shared["id"],
            workspace_shared["id"],
        }
        for dashboard in (project_shared, workspace_shared):
            response = await member.patch(
                f"/api/v1/dashboards/{dashboard['id']}", json={"name": "Mine now"}
            )
            assert response.status_code == 403, response.text
            assert (await member.delete(f"/api/v1/dashboards/{dashboard['id']}")).status_code == 403
    async with authed_client(env["admin"]) as admin:
        for dashboard in (project_shared, workspace_shared):
            response = await admin.patch(
                f"/api/v1/dashboards/{dashboard['id']}", json={"name": "Admin renamed"}
            )
            assert response.status_code == 200, response.text
    async with authed_client(env["outsider"]) as outsider:
        for dashboard in (private, project_shared, workspace_shared):
            assert (await outsider.get(f"/api/v1/dashboards/{dashboard['id']}")).status_code == 404
        listed = await outsider.get(f"/api/v1/workspaces/{workspace_id}/dashboards")
        assert listed.status_code == 404
    async with authed_client(env["viewer"]) as viewer:
        # A workspace viewer reads the workspace-shared dashboard but cannot edit.
        assert (await viewer.get(f"/api/v1/dashboards/{workspace_shared['id']}")).status_code == 200
        assert (
            await viewer.patch(f"/api/v1/dashboards/{workspace_shared['id']}", json={"name": "No"})
        ).status_code == 403
    async with authed_client(env["admin"]) as admin:
        # A private dashboard stays owner-only even for a workspace admin.
        assert (await admin.delete(f"/api/v1/dashboards/{private['id']}")).status_code == 404
        for dashboard in (project_shared, workspace_shared):
            assert (await admin.delete(f"/api/v1/dashboards/{dashboard['id']}")).status_code == 204
    async with authed_client(env["owner"]) as owner:
        assert (await owner.delete(f"/api/v1/dashboards/{private['id']}")).status_code == 204


# --- widgets --------------------------------------------------------------------


async def test_widget_crud_ordering_and_versions(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        dashboard = await _create_dashboard(client, env["workspace"].id)
        first = await _widget(client, dashboard["id"], "count", {"group_by": "status"})
        third = await _widget(client, dashboard["id"], "workload")
        # Insert at index 1: it must land between the two existing widgets.
        middle = await _widget(
            client, dashboard["id"], "completion", {"interval": "week"}, position=1
        )
        detail = await client.get(f"/api/v1/dashboards/{dashboard['id']}")
        assert [widget["id"] for widget in detail.json()["widgets"]] == [
            first["id"],
            middle["id"],
            third["id"],
        ]
        assert middle["title"] == "Completed over time"
        patched = await client.patch(
            f"/api/v1/dashboards/{dashboard['id']}/widgets/{middle['id']}",
            json={"title": "Weekly completions", "config": {"interval": "month"}, "version": 1},
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["version"] == 2
        assert patched.json()["config"] == {"interval": "month", "window_days": 30}
        stale = await client.patch(
            f"/api/v1/dashboards/{dashboard['id']}/widgets/{middle['id']}",
            json={"title": "Stale", "version": 1},
        )
        assert stale.status_code == 409, stale.text
        # Move it to the front.
        moved = await client.patch(
            f"/api/v1/dashboards/{dashboard['id']}/widgets/{middle['id']}",
            json={"position": 0},
        )
        assert moved.status_code == 200, moved.text
        detail = await client.get(f"/api/v1/dashboards/{dashboard['id']}")
        assert detail.json()["widgets"][0]["id"] == middle["id"]
        # A widget id from another dashboard is a 404, not a silent no-op.
        other_dashboard = await _create_dashboard(client, env["workspace"].id, name="Other")
        cross = await client.patch(
            f"/api/v1/dashboards/{other_dashboard['id']}/widgets/{middle['id']}",
            json={"title": "Cross"},
        )
        assert cross.status_code == 404, cross.text
        deleted = await client.delete(
            f"/api/v1/dashboards/{dashboard['id']}/widgets/{middle['id']}"
        )
        assert deleted.status_code == 204
        assert (
            await client.get(f"/api/v1/dashboards/{dashboard['id']}/widgets/{middle['id']}/data")
        ).status_code == 404


# --- aggregate correctness ------------------------------------------------------


async def test_count_widgets_aggregate_correctly(authed_client, db_session) -> None:
    env = await _env(db_session, second_project=False)
    project = env["project"]
    async with authed_client(env["owner"]) as client:
        await _task(
            client,
            project,
            "one",
            status_id=env["todo"].id,
            priority="high",
            assignees=[env["member"].id],
            custom_field_values=[{"field_id": env["field"].id, "value": "high"}],
        )
        await _task(
            client,
            project,
            "two",
            status_id=env["doing"].id,
            priority="low",
            assignees=[env["member"].id, env["viewer"].id],
            custom_field_values=[{"field_id": env["field"].id, "value": "low"}],
        )
        await _task(
            client,
            project,
            "three",
            status_id=env["done"].id,
            priority="high",
            assignee_id=env["owner"].id,
            custom_field_values=[{"field_id": env["field"].id, "value": "high"}],
        )
        await _task(client, project, "four", status_id=env["todo"].id)
        t5 = await _task(
            client,
            project,
            "deleted",
            status_id=env["todo"].id,
            assignees=[env["member"].id],
            custom_field_values=[{"field_id": env["field"].id, "value": "high"}],
        )
        deleted = await client.delete(f"/api/v1/tasks/{t5['id']}")
        assert deleted.status_code == 204, deleted.text

        dashboard = await _create_dashboard(client, env["workspace"].id)
        await _widget(client, dashboard["id"], "count", {"group_by": "status"})
        await _widget(client, dashboard["id"], "count", {"group_by": "assignee"})
        await _widget(client, dashboard["id"], "count", {"group_by": "priority"})
        await _widget(
            client,
            dashboard["id"],
            "count",
            {"group_by": "custom_field", "field_id": env["field"].id},
        )
        data = await _data(client, dashboard["id"])
        assert len(data["widgets"]) == 4

        status = _widget_by_title(data, "Tasks by status")
        assert status["total"] == 4
        assert _bucket_counts(status) == {"Todo": 2, "In Progress": 1, "Done": 1}

        assignee = _widget_by_title(data, "Tasks by assignee")
        assert assignee["total"] == 4  # distinct tasks, not the bucket sum
        assert _bucket_counts(assignee) == {
            "Owner Dash": 1,
            "Member Dash": 2,
            "Viewer Dash": 1,
            "Unassigned": 1,
        }

        priority = _widget_by_title(data, "Tasks by priority")
        assert priority["total"] == 4
        assert _bucket_counts(priority) == {"High": 2, "Low": 1, "None": 1}

        field = _widget_by_title(data, "Tasks by field")
        assert field["total"] == 4
        assert _bucket_counts(field) == {"High": 2, "Low": 1, "No value": 1}


async def test_completion_over_time_and_timezone(authed_client, db_session) -> None:
    env = await _env(db_session, second_project=False)
    project = env["project"]
    async with authed_client(env["owner"]) as client:
        done_a = await _task(client, project, "a", status_id=env["done"].id)
        done_b = await _task(client, project, "b", status_id=env["done"].id)
        done_c = await _task(client, project, "c", status_id=env["done"].id)
        outside = await _task(client, project, "outside", status_id=env["done"].id)
        dashboard = await _create_dashboard(client, env["workspace"].id)
        await _widget(client, dashboard["id"], "completion", {"interval": "day"})

    # Pin completion instants after the API stamped "now".
    await db_session.execute(
        update(Task)
        .where(Task.id == done_a["id"])
        .values(completed_at=datetime(2026, 1, 2, 2, 0, tzinfo=UTC))
    )
    await db_session.execute(
        update(Task)
        .where(Task.id == done_b["id"])
        .values(completed_at=datetime(2026, 1, 2, 3, 0, tzinfo=UTC))
    )
    await db_session.execute(
        update(Task)
        .where(Task.id == done_c["id"])
        .values(completed_at=datetime(2026, 1, 1, 23, 0, tzinfo=UTC))
    )
    await db_session.execute(
        update(Task)
        .where(Task.id == outside["id"])
        .values(completed_at=datetime(2025, 12, 20, 12, 0, tzinfo=UTC))
    )
    await db_session.commit()

    async with authed_client(env["owner"]) as client:
        window = {"date_from": "2026-01-01", "date_to": "2026-01-02"}
        utc = await client.patch(
            f"/api/v1/dashboards/{dashboard['id']}",
            json={"filters": {**window, "timezone": "UTC"}},
        )
        assert utc.status_code == 200, utc.text
        data = await _data(client, dashboard["id"])
        widget = _widget_by_title(data, "Completed over time")
        assert widget["total"] == 3
        assert [(point["bucket"], point["completed"]) for point in widget["completion"]] == [
            ("2026-01-01", 1),
            ("2026-01-02", 2),
        ]
        # New York is UTC-5: the two 02:00/03:00 UTC completions fall on Jan 1.
        # A minimal PostgreSQL install may ship without the IANA tz database
        # (pg_timezone_names empty); CI's postgres:19 image has it, so only
        # assert when the server can resolve the name.
        try:
            known_zones = set(
                (await db_session.execute(text("SELECT name FROM pg_timezone_names"))).scalars()
            )
        except DBAPIError:
            # Minimal PostgreSQL installs may ship without the IANA tz data;
            # the failed statement aborts this session's transaction only.
            await db_session.rollback()
            known_zones = set()
        if "America/New_York" in known_zones:
            ny = await client.patch(
                f"/api/v1/dashboards/{dashboard['id']}",
                json={"filters": {**window, "timezone": "America/New_York"}},
            )
            assert ny.status_code == 200, ny.text
            data = await _data(client, dashboard["id"])
            widget = _widget_by_title(data, "Completed over time")
            assert [(point["bucket"], point["completed"]) for point in widget["completion"]] == [
                ("2026-01-01", 3),
                ("2026-01-02", 0),
            ]


async def test_overdue_and_upcoming_widgets(authed_client, db_session) -> None:
    env = await _env(db_session, second_project=False)
    project = env["project"]
    today = datetime.now(UTC).date()
    async with authed_client(env["owner"]) as client:
        overdue_old = await _task(
            client, project, "overdue old", due_date=(today - timedelta(days=2)).isoformat()
        )
        overdue_new = await _task(
            client, project, "overdue new", due_date=(today - timedelta(days=1)).isoformat()
        )
        due_today = await _task(client, project, "today", due_date=today.isoformat())
        await _task(client, project, "soon", due_date=(today + timedelta(days=3)).isoformat())
        await _task(client, project, "far", due_date=(today + timedelta(days=30)).isoformat())
        await _task(
            client,
            project,
            "finished",
            status_id=env["done"].id,
            due_date=(today - timedelta(days=5)).isoformat(),
        )
        await _task(client, project, "no due")
        dashboard = await _create_dashboard(client, env["workspace"].id)
        await _widget(client, dashboard["id"], "overdue", {"mode": "overdue", "horizon_days": 7})
        data = await _data(client, dashboard["id"])
        widget = _widget_by_title(data, "Overdue and upcoming")
        overdue = widget["overdue"]
        assert overdue["overdue_count"] == 2
        assert overdue["upcoming_count"] == 2
        assert [task["id"] for task in overdue["tasks"]] == [
            overdue_old["id"],
            overdue_new["id"],
        ]
        assert overdue["tasks"][0]["key"] == f"DSP-{overdue_old['task_number']}"
        assert widget["total"] == 2

    async with authed_client(env["owner"]) as client:
        detail = await client.get(f"/api/v1/dashboards/{dashboard['id']}")
        widget_id = detail.json()["widgets"][0]["id"]
        await client.patch(
            f"/api/v1/dashboards/{dashboard['id']}/widgets/{widget_id}",
            json={"config": {"mode": "upcoming", "horizon_days": 7, "limit": 1}},
        )
        data = await _data(client, dashboard["id"])
        upcoming = data["widgets"][0]["overdue"]
        assert upcoming["mode"] == "upcoming"
        assert [task["id"] for task in upcoming["tasks"]] == [due_today["id"]]


async def test_workload_by_assignee(authed_client, db_session) -> None:
    env = await _env(db_session, second_project=False)
    project = env["project"]
    yesterday = (datetime.now(UTC).date() - timedelta(days=1)).isoformat()
    async with authed_client(env["owner"]) as client:
        await _task(
            client,
            project,
            "member 3",
            assignees=[env["member"].id],
            estimate=3,
            due_date=yesterday,
        )
        await _task(
            client,
            project,
            "member and viewer 5",
            assignees=[env["member"].id, env["viewer"].id],
            estimate=5,
        )
        await _task(client, project, "viewer 2", assignees=[env["viewer"].id], estimate=2)
        await _task(client, project, "unassigned 1", estimate=1)
        await _task(
            client,
            project,
            "done",
            status_id=env["done"].id,
            assignees=[env["member"].id],
            estimate=100,
        )
        dashboard = await _create_dashboard(client, env["workspace"].id)
        await _widget(client, dashboard["id"], "workload")
        data = await _data(client, dashboard["id"])
        widget = _widget_by_title(data, "Workload by assignee")
        rows = {row["display_name"]: row for row in widget["workload"]}
        assert set(rows) == {"Member Dash", "Viewer Dash", "Unassigned"}
        assert rows["Member Dash"]["open_tasks"] == 2
        assert rows["Member Dash"]["estimate_total"] == 8
        assert rows["Member Dash"]["overdue_tasks"] == 1
        assert rows["Viewer Dash"]["open_tasks"] == 2
        assert rows["Viewer Dash"]["estimate_total"] == 7
        assert rows["Unassigned"]["open_tasks"] == 1
        # Assignments, not distinct tasks: the shared task counts per person.
        assert widget["total"] == 5


# --- visibility and filters -----------------------------------------------------


async def test_cross_project_dashboard_only_aggregates_visible_projects(
    authed_client, db_session
) -> None:
    env = await _env(db_session)
    project_a, project_b = env["project"], env["other"]
    async with authed_client(env["owner"]) as client:
        await _task(client, project_a, "a", status_id=env["todo"].id)
        await _task(client, project_a, "a2", status_id=env["done"].id)
        await _task(client, project_b, "b", status_id=env["other_todo"].id)
        await _task(client, project_b, "b2", status_id=env["other_todo"].id)
    # Admin is a member of both projects and shares a workspace dashboard.
    async with authed_client(env["admin"]) as client:
        shared = await _create_dashboard(
            client,
            env["workspace"].id,
            name="Cross project",
            sharing="workspace",
            filters={"project_ids": [project_a.id, project_b.id]},
        )
        await _widget(client, shared["id"], "count", {"group_by": "status"})
    # Member sees only project A (project-private), so only its 2 tasks count.
    async with authed_client(env["member"]) as client:
        data = await _data(client, shared["id"])
        assert data["project_ids"] == [project_a.id]
        # The echoed filters are intersected too: no pinned invisible id leaks.
        assert data["filters"]["project_ids"] == [project_a.id]
        widget = data["widgets"][0]
        assert widget["total"] == 2
        assert _bucket_counts(widget) == {"Todo": 1, "Done": 1}
    # A workspace admin sees both projects.
    async with authed_client(env["admin"]) as client:
        data = await _data(client, shared["id"])
        assert data["project_ids"] == [project_a.id, project_b.id]
        assert data["widgets"][0]["total"] == 4


async def test_status_assignee_and_date_filters(authed_client, db_session) -> None:
    env = await _env(db_session, second_project=False)
    project = env["project"]
    async with authed_client(env["owner"]) as client:
        await _task(
            client,
            project,
            "todo member",
            status_id=env["todo"].id,
            assignees=[env["member"].id],
            due_date="2026-02-10",
        )
        await _task(
            client,
            project,
            "todo viewer",
            status_id=env["todo"].id,
            assignees=[env["viewer"].id],
            due_date="2026-02-20",
        )
        await _task(
            client,
            project,
            "doing member",
            status_id=env["doing"].id,
            assignees=[env["member"].id],
            due_date="2026-02-15",
        )
        dashboard = await _create_dashboard(
            client,
            env["workspace"].id,
            filters={
                "status_ids": [env["todo"].id],
                "assignee_ids": [env["member"].id],
                "date_from": "2026-02-01",
                "date_to": "2026-02-28",
            },
        )
        await _widget(client, dashboard["id"], "count", {"group_by": "status"})
        data = await _data(client, dashboard["id"])
        assert data["widgets"][0]["total"] == 1
        assert _bucket_counts(data["widgets"][0]) == {"Todo": 1}
        narrowed = await client.patch(
            f"/api/v1/dashboards/{dashboard['id']}",
            json={"filters": {"date_from": "2026-02-21", "date_to": "2026-02-28"}},
        )
        assert narrowed.status_code == 200, narrowed.text
        data = await _data(client, dashboard["id"])
        assert data["widgets"][0]["total"] == 0
        assert data["widgets"][0]["buckets"] == []


async def test_subtask_filter(authed_client, db_session) -> None:
    env = await _env(db_session, second_project=False)
    project = env["project"]
    async with authed_client(env["owner"]) as client:
        parent = await _task(client, project, "parent")
        await _task(client, project, "child", parent_task_id=parent["id"])
        dashboard = await _create_dashboard(client, env["workspace"].id)
        await _widget(client, dashboard["id"], "count", {"group_by": "priority"})
        data = await _data(client, dashboard["id"])
        assert data["widgets"][0]["total"] == 1  # subtasks excluded by default
        await client.patch(
            f"/api/v1/dashboards/{dashboard['id']}",
            json={"filters": {"include_subtasks": True}},
        )
        data = await _data(client, dashboard["id"])
        assert data["widgets"][0]["total"] == 2


# --- project dashboard ----------------------------------------------------------


async def test_project_dashboard_endpoint(authed_client, db_session) -> None:
    env = await _env(db_session, second_project=False)
    project = env["project"]
    async with authed_client(env["owner"]) as client:
        await _task(client, project, "one", status_id=env["todo"].id)
        response = await client.get(f"/api/v1/projects/{project.id}/dashboard")
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["dashboard_id"] is None
        assert body["project_ids"] == [project.id]
        assert body["filters"]["project_ids"] == [project.id]
        assert [widget["kind"] for widget in body["widgets"]] == [
            "count",
            "count",
            "count",
            "completion",
            "overdue",
            "workload",
            "time",
        ]
        assert body["widgets"][0]["total"] == 1
        exported = await client.get(f"/api/v1/projects/{project.id}/dashboard/export")
        assert exported.status_code == 200, exported.text
        csv_body = exported.text.lstrip("﻿")
        assert csv_body.startswith("# Dash A dashboard")
        assert "# Tasks by status" in csv_body
        assert "Group,Count" in csv_body
        assert "Todo,1" in csv_body
    async with authed_client(env["member"]) as member:
        assert (await member.get(f"/api/v1/projects/{project.id}/dashboard")).status_code == 200
    async with authed_client(env["outsider"]) as outsider:
        assert (await outsider.get(f"/api/v1/projects/{project.id}/dashboard")).status_code == 404


# --- CSV export -----------------------------------------------------------------


async def test_csv_exports(authed_client, db_session) -> None:
    env = await _env(db_session, second_project=False)
    project = env["project"]
    yesterday = (datetime.now(UTC).date() - timedelta(days=1)).isoformat()
    async with authed_client(env["owner"]) as client:
        await _task(client, project, "=1+1", status_id=env["todo"].id, due_date=yesterday)
        dashboard = await _create_dashboard(client, env["workspace"].id)
        count = await _widget(client, dashboard["id"], "count", {"group_by": "status"})
        overdue = await _widget(client, dashboard["id"], "overdue", {"mode": "overdue"})
        widget_csv = await client.get(
            f"/api/v1/dashboards/{dashboard['id']}/widgets/{count['id']}/export"
        )
        assert widget_csv.status_code == 200, widget_csv.text
        assert widget_csv.headers["content-type"].startswith("text/csv")
        assert "attachment" in widget_csv.headers["content-disposition"]
        body = widget_csv.text.lstrip("\ufeff")
        assert body.splitlines()[0] == "Group,Count"
        assert "Todo,1" in body
        overdue_csv = await client.get(
            f"/api/v1/dashboards/{dashboard['id']}/widgets/{overdue['id']}/export"
        )
        overdue_body = overdue_csv.text.lstrip("\ufeff")
        assert "'=1+1" in overdue_body  # formula neutralised
        assert ",=1+1" not in overdue_body
        full = await client.get(f"/api/v1/dashboards/{dashboard['id']}/export")
        assert full.status_code == 200, full.text
        full_body = full.text.lstrip("\ufeff")
        assert full_body.startswith("# Report")
        assert "# Tasks by status" in full_body
        assert "# Overdue and upcoming" in full_body
        bad = await client.get(f"/api/v1/dashboards/{dashboard['id']}/export?format=json")
        assert bad.status_code == 422, bad.text
    async with authed_client(env["member"]) as member:
        denied = await member.get(
            f"/api/v1/dashboards/{dashboard['id']}/widgets/{count['id']}/export"
        )
        assert denied.status_code == 404


# --- query budget and performance ----------------------------------------------


def _count_selects(engine, statements: list[str]):
    def before(conn, cursor, statement, parameters, context, executemany):  # noqa: ANN001
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    event.listen(engine, "before_cursor_execute", before)
    return lambda: event.remove(engine, "before_cursor_execute", before)


async def test_dashboard_data_query_budget(authed_client, db_session) -> None:
    env = await _env(db_session, second_project=False)
    async with authed_client(env["owner"]) as client:
        dashboard = await _create_dashboard(client, env["workspace"].id)
        for kind, config in (
            ("count", {"group_by": "status"}),
            ("count", {"group_by": "assignee"}),
            ("count", {"group_by": "priority"}),
            ("count", {"group_by": "custom_field", "field_id": env["field"].id}),
            ("completion", {"interval": "week"}),
            ("overdue", {}),
            ("workload", {}),
        ):
            await _widget(client, dashboard["id"], kind, config)

        engine = db_session.get_bind()
        statements: list[str] = []
        remove = _count_selects(engine, statements)
        try:
            await _data(client, dashboard["id"])
        finally:
            remove()
        # Budget (docs/dashboards.md): scope resolution plus <= 4 per widget.
        assert len(statements) <= 5 + 4 * 7, len(statements)


async def test_dashboard_data_performance(authed_client, db_session) -> None:
    env = await _env(db_session)
    project = env["project"]
    today = datetime.now(UTC).date()
    tasks = [
        Task(
            project_id=project.id,
            workspace_id=env["workspace"].id,
            status_id=env["todo"].id if index % 3 else env["done"].id,
            task_number=1000 + index,
            title=f"perf {index}",
            creator_id=env["owner"].id,
            position_key=initial_key(),
            priority=("low", "medium", "high")[index % 3],
            due_date=today + timedelta(days=index % 30 - 10),
            estimate=index % 5,
            completed_at=(
                datetime.now(UTC) - timedelta(days=index % 20) if index % 3 == 0 else None
            ),
        )
        for index in range(1200)
    ]
    db_session.add_all(tasks)
    await db_session.commit()
    async with authed_client(env["owner"]) as client:
        dashboard = await _create_dashboard(
            client,
            env["workspace"].id,
            sharing="workspace",
        )
        for kind, config in (
            ("count", {"group_by": "status"}),
            ("count", {"group_by": "assignee"}),
            ("count", {"group_by": "priority"}),
            ("completion", {"interval": "day", "window_days": 30}),
            ("overdue", {}),
            ("workload", {}),
        ):
            await _widget(client, dashboard["id"], kind, config)
        timings: list[float] = []
        for _ in range(5):
            started = time.perf_counter()
            data = await _data(client, dashboard["id"])
            timings.append(time.perf_counter() - started)
        assert data["widgets"][0]["total"] == 1200
        timings.sort()
        # p95 = the last of 5 samples. The documented target is a soft one;
        # this bound only catches an accidental N+1 or full-table blow-up.
        p95 = timings[-1]
        assert p95 < 2.0, timings


async def test_count_by_multi_select_and_checkbox_fields(authed_client, db_session) -> None:
    env = await _env(db_session, second_project=False)
    project = env["project"]
    multi = CustomField(
        workspace_id=env["workspace"].id,
        name="Teams",
        field_type="multi_select",
        options=[
            {"id": "api", "label": "API", "color": None},
            {"id": "web", "label": "Web", "color": None},
        ],
    )
    checkbox = CustomField(workspace_id=env["workspace"].id, name="Flagged", field_type="checkbox")
    db_session.add_all([multi, checkbox])
    await db_session.flush()
    db_session.add_all(
        [
            ProjectCustomField(
                project_id=project.id, field_id=multi.id, position_key=initial_key()
            ),
            ProjectCustomField(
                project_id=project.id, field_id=checkbox.id, position_key=initial_key()
            ),
        ]
    )
    await db_session.commit()
    async with authed_client(env["owner"]) as client:
        await _task(
            client,
            project,
            "one",
            custom_field_values=[
                {"field_id": multi.id, "value": ["api", "web"]},
                {"field_id": checkbox.id, "value": True},
            ],
        )
        await _task(
            client,
            project,
            "two",
            custom_field_values=[
                {"field_id": multi.id, "value": ["api"]},
                {"field_id": checkbox.id, "value": False},
            ],
        )
        await _task(client, project, "three")
        dashboard = await _create_dashboard(client, env["workspace"].id)
        await _widget(
            client, dashboard["id"], "count", {"group_by": "custom_field", "field_id": multi.id}
        )
        await _widget(
            client,
            dashboard["id"],
            "count",
            {"group_by": "custom_field", "field_id": checkbox.id},
        )
        data = await _data(client, dashboard["id"])
        teams = data["widgets"][0]
        # First widget: a multi-select task counts in every selected option.
        assert teams["total"] == 3
        assert _bucket_counts(teams) == {"API": 2, "Web": 1, "No value": 1}
        flag = data["widgets"][1]
        assert _bucket_counts(flag) == {"Checked": 1, "Unchecked": 1, "No value": 1}


async def test_project_member_without_workspace_membership_reads_shared_dashboard(
    authed_client, db_session
) -> None:
    env = await _env(db_session, second_project=False)
    project_only = await create_user(db_session, "project-only")
    await add_project_member(db_session, env["project"], project_only, "member")
    async with authed_client(env["owner"]) as client:
        shared = await _create_dashboard(
            client,
            env["workspace"].id,
            sharing="project",
            project_id=env["project"].id,
        )
        await _widget(client, shared["id"], "count", {"group_by": "status"})
    async with authed_client(project_only) as client:
        # Project-shared: visible through project membership alone.
        assert (await client.get(f"/api/v1/dashboards/{shared['id']}")).status_code == 200
        data = await _data(client, shared["id"])
        assert data["project_ids"] == [env["project"].id]
        # The workspace index itself stays workspace-member scoped.
        listed = await client.get(f"/api/v1/workspaces/{env['workspace'].id}/dashboards")
        assert listed.status_code == 404


# --- review follow-ups ----------------------------------------------------------


def test_day_start_is_dst_aware() -> None:
    """Local midnight is computed per day, so DST transitions shift UTC."""
    zone = ZoneInfo("America/New_York")
    # 2026-03-08 is the spring-forward day (EST -> EDT).
    assert _day_start(date(2026, 3, 8), zone) == datetime(2026, 3, 8, 5, tzinfo=UTC)
    assert _day_start(date(2026, 3, 9), zone) == datetime(2026, 3, 9, 4, tzinfo=UTC)


async def test_workload_include_estimate_flag(authed_client, db_session) -> None:
    env = await _env(db_session, second_project=False)
    async with authed_client(env["owner"]) as client:
        await _task(client, env["project"], "est", assignees=[env["member"].id], estimate=5)
        dashboard = await _create_dashboard(client, env["workspace"].id)
        widget = await _widget(client, dashboard["id"], "workload")
        data = await _data(client, dashboard["id"])
        assert data["widgets"][0]["workload"][0]["estimate_total"] == 5
        off = await client.patch(
            f"/api/v1/dashboards/{dashboard['id']}/widgets/{widget['id']}",
            json={"config": {"include_estimate": False}},
        )
        assert off.status_code == 200, off.text
        data = await _data(client, dashboard["id"])
        row = data["widgets"][0]["workload"][0]
        # Estimates are simply not computed: null, not a misleading zero.
        assert row["estimate_total"] is None
        assert row["open_tasks"] == 1


async def test_csv_section_headers_cannot_start_a_formula(authed_client, db_session) -> None:
    env = await _env(db_session, second_project=False)
    async with authed_client(env["owner"]) as client:
        dashboard = await _create_dashboard(
            client, env["workspace"].id, name="Report\n=cmd|'/c calc'!A0"
        )
        await _widget(
            client,
            dashboard["id"],
            "count",
            {"group_by": "status"},
            title="x\r\n=1+1",
        )
        exported = await client.get(f"/api/v1/dashboards/{dashboard['id']}/export")
        assert exported.status_code == 200, exported.text
        body = exported.text.lstrip("\ufeff")
        # No exported line may begin with a formula character.
        assert [line for line in body.splitlines() if line[:1] in ("=", "+", "-", "@")] == []
        # Newlines collapse into the header instead of splitting a record.
        assert "# Report =cmd|'/c calc'!A0" in body
        assert "# x =1+1" in body


async def test_completion_window_starts_at_the_range(authed_client, db_session) -> None:
    env = await _env(db_session, second_project=False)
    async with authed_client(env["owner"]) as client:
        early = await _task(client, env["project"], "early", status_id=env["done"].id)
        late = await _task(client, env["project"], "late", status_id=env["done"].id)
        dashboard = await _create_dashboard(
            client,
            env["workspace"].id,
            filters={"date_from": "2026-01-09", "date_to": "2026-01-15"},
        )
        await _widget(client, dashboard["id"], "completion", {"interval": "week"})
    await db_session.execute(
        update(Task)
        .where(Task.id == early["id"])
        .values(completed_at=datetime(2026, 1, 6, 12, tzinfo=UTC))
    )
    await db_session.execute(
        update(Task)
        .where(Task.id == late["id"])
        .values(completed_at=datetime(2026, 1, 13, 12, tzinfo=UTC))
    )
    await db_session.commit()
    async with authed_client(env["owner"]) as client:
        data = await _data(client, dashboard["id"])
        points = [
            (point["bucket"], point["completed"]) for point in data["widgets"][0]["completion"]
        ]
        # Jan 6 falls in the floored week of Jan 5 but before the range start.
        assert points == [("2026-01-05", 0), ("2026-01-12", 1)]


async def test_scope_change_prunes_other_users_defaults(authed_client, db_session) -> None:
    env = await _env(db_session, second_project=False)
    async with authed_client(env["owner"]) as client:
        shared = await _create_dashboard(client, env["workspace"].id, sharing="workspace")
        assert (await client.put(f"/api/v1/dashboards/{shared['id']}/default")).status_code == 200
    async with authed_client(env["member"]) as client:
        assert (await client.put(f"/api/v1/dashboards/{shared['id']}/default")).status_code == 200
    async with authed_client(env["owner"]) as client:
        narrowed = await client.patch(
            f"/api/v1/dashboards/{shared['id']}",
            json={"sharing": "project", "project_id": env["project"].id},
        )
        assert narrowed.status_code == 200, narrowed.text
    rows = list(
        (
            await db_session.scalars(
                select(DashboardDefault).where(DashboardDefault.dashboard_id == shared["id"])
            )
        ).all()
    )
    # The owner always keeps read access; everyone else's stale default is gone.
    assert [row.user_id for row in rows] == [env["owner"].id]


async def test_filter_normalisation_caps_and_dedupes(authed_client, db_session) -> None:
    env = await _env(db_session, second_project=False)
    async with authed_client(env["owner"]) as client:
        created = await _create_dashboard(
            client,
            env["workspace"].id,
            filters={
                "priority": ["high", "high", "low"],
                "project_ids": [env["project"].id, env["project"].id],
            },
        )
        assert created["filters"]["priority"] == ["high", "low"]
        assert created["filters"]["project_ids"] == [env["project"].id]
        too_long = await client.post(
            f"/api/v1/workspaces/{env['workspace'].id}/dashboards",
            json={"name": "Long", "description": "d" * 2001},
        )
        assert too_long.status_code == 422, too_long.text
        ok = await client.post(
            f"/api/v1/workspaces/{env['workspace'].id}/dashboards",
            json={"name": "Long", "description": "d" * 2000},
        )
        assert ok.status_code == 201, ok.text


async def test_extreme_date_range_is_a_validation_error(authed_client, db_session) -> None:
    env = await _env(db_session, second_project=False)
    async with authed_client(env["owner"]) as client:
        dashboard = await _create_dashboard(client, env["workspace"].id)
        await _widget(client, dashboard["id"], "count", {"group_by": "status"})
        for bad in (
            {"date_to": "9999-12-31"},
            {"date_from": "9999-12-30"},
            {"date_from": "9999-06-01"},
        ):
            response = await client.patch(
                f"/api/v1/dashboards/{dashboard['id']}", json={"filters": bad}
            )
            assert response.status_code == 422, (bad, response.text)
        allowed = await client.patch(
            f"/api/v1/dashboards/{dashboard['id']}",
            json={"filters": {"date_to": "9999-12-30"}},
        )
        assert allowed.status_code == 200, allowed.text
        # Reading the report with the largest storable bound must not overflow.
        assert (await _data(client, dashboard["id"]))["dashboard_id"] == dashboard["id"]


async def test_priority_filter(authed_client, db_session) -> None:
    env = await _env(db_session, second_project=False)
    async with authed_client(env["owner"]) as client:
        await _task(client, env["project"], "high", priority="high")
        await _task(client, env["project"], "low", priority="low")
        await _task(client, env["project"], "high two", priority="high")
        dashboard = await _create_dashboard(
            client, env["workspace"].id, filters={"priority": ["high"]}
        )
        await _widget(client, dashboard["id"], "count", {"group_by": "priority"})
        data = await _data(client, dashboard["id"])
        assert data["widgets"][0]["total"] == 2
        assert _bucket_counts(data["widgets"][0]) == {"High": 2}


async def test_widget_write_authorization(authed_client, db_session) -> None:
    env = await _env(db_session, second_project=False)
    async with authed_client(env["owner"]) as client:
        shared = await _create_dashboard(
            client,
            env["workspace"].id,
            sharing="project",
            project_id=env["project"].id,
        )
        widget = await _widget(client, shared["id"], "count", {"group_by": "status"})
    async with authed_client(env["member"]) as member:
        assert (await member.get(f"/api/v1/dashboards/{shared['id']}")).status_code == 200
        assert (
            await member.post(
                f"/api/v1/dashboards/{shared['id']}/widgets",
                json={"kind": "workload"},
            )
        ).status_code == 403
        assert (
            await member.patch(
                f"/api/v1/dashboards/{shared['id']}/widgets/{widget['id']}",
                json={"title": "Mine"},
            )
        ).status_code == 403
        assert (
            await member.delete(f"/api/v1/dashboards/{shared['id']}/widgets/{widget['id']}")
        ).status_code == 403
    async with authed_client(env["viewer"]) as viewer:
        assert (
            await viewer.patch(
                f"/api/v1/dashboards/{shared['id']}/widgets/{widget['id']}",
                json={"title": "No"},
            )
        ).status_code == 403
    async with authed_client(env["outsider"]) as outsider:
        assert (
            await outsider.post(
                f"/api/v1/dashboards/{shared['id']}/widgets", json={"kind": "workload"}
            )
        ).status_code == 404
    async with authed_client(env["admin"]) as admin:
        created = await admin.post(
            f"/api/v1/dashboards/{shared['id']}/widgets", json={"kind": "workload"}
        )
        assert created.status_code == 201, created.text
        patched = await admin.patch(
            f"/api/v1/dashboards/{shared['id']}/widgets/{widget['id']}",
            json={"title": "Admin renamed"},
        )
        assert patched.status_code == 200, patched.text
        assert (
            await admin.delete(f"/api/v1/dashboards/{shared['id']}/widgets/{widget['id']}")
        ).status_code == 204


async def test_can_write_flag(authed_client, db_session) -> None:
    env = await _env(db_session, second_project=False)
    async with authed_client(env["owner"]) as owner:
        project_shared = await _create_dashboard(
            owner,
            env["workspace"].id,
            sharing="project",
            project_id=env["project"].id,
        )
        workspace_shared = await _create_dashboard(owner, env["workspace"].id, sharing="workspace")
        assert (await owner.get(f"/api/v1/dashboards/{project_shared['id']}")).json()[
            "can_write"
        ] is True
    async with authed_client(env["member"]) as member:
        assert (await member.get(f"/api/v1/dashboards/{project_shared['id']}")).json()[
            "can_write"
        ] is False
    async with authed_client(env["viewer"]) as viewer:
        assert (await viewer.get(f"/api/v1/dashboards/{workspace_shared['id']}")).json()[
            "can_write"
        ] is False
    async with authed_client(env["admin"]) as admin:
        assert (await admin.get(f"/api/v1/dashboards/{project_shared['id']}")).json()[
            "can_write"
        ] is True
        assert (await admin.get(f"/api/v1/dashboards/{workspace_shared['id']}")).json()[
            "can_write"
        ] is True
