"""Goals/OKRs, portfolios and strategy map (EAB-102 / E22).

Real HTTP + PostgreSQL coverage: CRUD, workspace/project visibility, hidden
project leakage through goal/portfolio rollups, version concurrency, link
caps, health rules, strategy map and dashboard goal/portfolio widgets.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from sqlalchemy import update

from app.models import Task
from tests.api_helpers import (
    add_project_member,
    add_workspace_member,
    create_project,
    create_seeded_project,
    create_user,
    create_workspace,
    error_identity,
)


async def _env(db_session, *, name: str = "Goals"):
    owner = await create_user(db_session, f"owner-{name.lower()}")
    admin = await create_user(db_session, f"admin-{name.lower()}")
    member = await create_user(db_session, f"member-{name.lower()}")
    viewer = await create_user(db_session, f"viewer-{name.lower()}")
    outsider = await create_user(db_session, f"outsider-{name.lower()}")
    other_member = await create_user(db_session, f"other-{name.lower()}")
    workspace = await create_workspace(db_session, name=name)
    for user, role in (
        (owner, "owner"),
        (admin, "admin"),
        (member, "member"),
        (viewer, "viewer"),
        (other_member, "member"),
    ):
        await add_workspace_member(db_session, workspace, user, role)
    project, _b, todo, doing, done = await create_seeded_project(
        db_session, workspace, name=f"{name} Alpha", key_prefix="GLS"
    )
    for user, role in (
        (owner, "owner"),
        (admin, "admin"),
        (member, "member"),
        (viewer, "viewer"),
    ):
        await add_project_member(db_session, project, user, role)
    hidden, _hb, h_todo, _hd, h_done = await create_seeded_project(
        db_session, workspace, name=f"{name} Hidden", key_prefix="HID"
    )
    await add_project_member(db_session, hidden, owner, "owner")
    await add_project_member(db_session, hidden, admin, "admin")
    return {
        "owner": owner,
        "admin": admin,
        "member": member,
        "viewer": viewer,
        "outsider": outsider,
        "other_member": other_member,
        "workspace": workspace,
        "project": project,
        "todo": todo,
        "doing": doing,
        "done": done,
        "hidden": hidden,
        "h_todo": h_todo,
        "h_done": h_done,
    }


async def _task(client, project, title: str, **fields) -> dict:
    body = {"title": title, **fields}
    response = await client.post(f"/api/v1/projects/{project.id}/tasks", json=body)
    assert response.status_code == 201, response.text
    return response.json()


async def _complete(db_session, task_id: int) -> None:
    await db_session.execute(
        update(Task).where(Task.id == task_id).values(completed_at=datetime.now(UTC))
    )
    await db_session.commit()


async def _goal(client, workspace_id: int, **body) -> dict:
    response = await client.post(
        f"/api/v1/workspaces/{workspace_id}/goals", json={"title": "Goal", **body}
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _portfolio(client, workspace_id: int, **body) -> dict:
    response = await client.post(
        f"/api/v1/workspaces/{workspace_id}/portfolios", json={"name": "Book", **body}
    )
    assert response.status_code == 201, response.text
    return response.json()


# --- goal CRUD, validation and versions ---------------------------------------


async def test_goal_crud_validation_and_version(authed_client, db_session) -> None:
    env = await _env(db_session, name="GoalCrud")
    workspace_id = env["workspace"].id
    async with authed_client(env["owner"]) as client:
        created = await _goal(client, workspace_id, title="  Grow ARR  ", progress=35)
        assert created["title"] == "Grow ARR"
        assert created["kind"] == "objective"
        assert created["status"] == "not_started"
        assert created["progress_mode"] == "manual"
        assert created["progress"] == 35 and created["progress_total"] == 0
        assert created["owner_id"] == env["owner"].id
        assert created["owner_display_name"] == env["owner"].display_name
        assert created["can_write"] is True and created["version"] == 1
        assert created["linked_projects"] == [] and created["linked_tasks"] == []

        listed = await client.get(f"/api/v1/workspaces/{workspace_id}/goals")
        assert listed.status_code == 200, listed.text
        assert [row["id"] for row in listed.json()["items"]] == [created["id"]]
        assert "linked_tasks" not in listed.json()["items"][0]

        patched = await client.patch(
            f"/api/v1/goals/{created['id']}",
            json={"title": "Grow NRR", "status": "on_track", "progress": 50, "version": 1},
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["version"] == 2
        assert patched.json()["progress"] == 50
        stale = await client.patch(
            f"/api/v1/goals/{created['id']}", json={"title": "Stale", "version": 1}
        )
        assert stale.status_code == 409, stale.text
        assert stale.json()["code"] == "version_conflict"
        # A PATCH with no changes still succeeds without bumping the version.
        noop = await client.patch(f"/api/v1/goals/{created['id']}", json={"title": "Grow NRR"})
        assert noop.status_code == 200 and noop.json()["version"] == 2

        # Key result with parent objective; objective cannot parent itself.
        kr = await _goal(
            client,
            workspace_id,
            title="Land 3 enterprise logos",
            kind="key_result",
            parent_goal_id=created["id"],
            owner_id=env["member"].id,
        )
        assert kr["kind"] == "key_result" and kr["parent_goal_id"] == created["id"]
        assert kr["owner_id"] == env["member"].id
        bad_parent = await client.post(
            f"/api/v1/workspaces/{workspace_id}/goals",
            json={
                "title": "Bad",
                "kind": "key_result",
                "parent_goal_id": kr["id"],
            },
        )
        assert bad_parent.status_code == 422, bad_parent.text
        bad_objective_parent = await client.post(
            f"/api/v1/workspaces/{workspace_id}/goals",
            json={"title": "Bad", "kind": "objective", "parent_goal_id": created["id"]},
        )
        assert bad_objective_parent.status_code == 422
        # An objective with children cannot become a key result.
        flip = await client.patch(f"/api/v1/goals/{created['id']}", json={"kind": "key_result"})
        assert flip.status_code == 422, flip.text
        # Progress cannot be written in a rollup mode.
        linked = await client.patch(
            f"/api/v1/goals/{created['id']}",
            json={"progress_mode": "projects", "progress": 80},
        )
        assert linked.status_code == 422, linked.text

        for bad in (
            {"title": "Bad", "progress_mode": "projects", "progress": 50},
            {"title": "Bad", "owner_id": env["outsider"].id},
            {"title": "Bad", "progress": 101},
            {"title": "", "progress": -1},
        ):
            response = await client.post(f"/api/v1/workspaces/{workspace_id}/goals", json=bad)
            assert response.status_code == 422, (bad, response.text)

        # Filters by kind/status/owner/parent.
        filtered = await client.get(f"/api/v1/workspaces/{workspace_id}/goals?kind=key_result")
        assert [row["id"] for row in filtered.json()["items"]] == [kr["id"]]
        by_parent = await client.get(
            f"/api/v1/workspaces/{workspace_id}/goals?parent_goal_id={created['id']}"
        )
        assert [row["id"] for row in by_parent.json()["items"]] == [kr["id"]]

        # Deleting the objective leaves the key result with a null parent.
        deleted = await client.delete(f"/api/v1/goals/{created['id']}")
        assert deleted.status_code == 204
        assert (await client.get(f"/api/v1/goals/{created['id']}")).status_code == 404
        orphan = await client.get(f"/api/v1/goals/{kr['id']}")
        assert orphan.status_code == 200 and orphan.json()["parent_goal_id"] is None
        assert (await client.delete(f"/api/v1/goals/{kr['id']}")).status_code == 204


# --- authorization --------------------------------------------------------------


async def test_goal_and_portfolio_authz(authed_client, db_session) -> None:
    env = await _env(db_session, name="GoalAuthz")
    workspace_id = env["workspace"].id
    async with authed_client(env["member"]) as member:
        goal = await _goal(member, workspace_id, title="Member goal")
        portfolio = await _portfolio(member, workspace_id, name="Member book")
        # Members link visible projects they belong to.
        linked = await member.put(f"/api/v1/goals/{goal['id']}/projects/{env['project'].id}")
        assert linked.status_code == 200, linked.text
        assert linked.json()["version"] == 2
        # Idempotent re-link does not bump the version again.
        idempotent = await member.put(f"/api/v1/goals/{goal['id']}/projects/{env['project'].id}")
        assert idempotent.status_code == 200 and idempotent.json()["version"] == 2

    async with authed_client(env["other_member"]) as other_client:
        # Another plain member can read but not edit a peer's goal/portfolio.
        assert (await other_client.get(f"/api/v1/goals/{goal['id']}")).status_code == 200
        refused = await other_client.patch(f"/api/v1/goals/{goal['id']}", json={"title": "Hijack"})
        assert refused.status_code == 403, refused.text
        assert (await other_client.delete(f"/api/v1/goals/{goal['id']}")).status_code == 403
        assert (
            await other_client.delete(f"/api/v1/portfolios/{portfolio['id']}")
        ).status_code == 403
        # The other member joins the project as a plain member (not viewer)
        # so later checks exercise the owner/admin role gates only.
        await add_project_member(db_session, env["project"], env["other_member"], "member")
    async with authed_client(env["owner"]) as owner:
        # Workspace owners (admin+) may edit a member's goal and link a
        # hidden project only they can see.
        assert (await owner.get(f"/api/v1/goals/{goal['id']}")).status_code == 200
        hidden_link = await owner.put(f"/api/v1/goals/{goal['id']}/projects/{env['hidden'].id}")
        assert hidden_link.status_code == 200, hidden_link.text

    async with authed_client(env["viewer"]) as viewer:
        # Viewers read workspace goals/portfolios but cannot write.
        assert (await viewer.get(f"/api/v1/goals/{goal['id']}")).status_code == 200
        assert (await viewer.get(f"/api/v1/portfolios/{portfolio['id']}")).status_code == 200
        create = await viewer.post(
            f"/api/v1/workspaces/{workspace_id}/goals", json={"title": "Nope"}
        )
        assert create.status_code == 403, create.text
        patch = await viewer.patch(f"/api/v1/goals/{goal['id']}", json={"title": "Nope"})
        assert patch.status_code == 403
        assert (
            await viewer.put(f"/api/v1/goals/{goal['id']}/projects/{env['project'].id}")
        ).status_code == 403
        assert (
            await viewer.post(
                f"/api/v1/workspaces/{workspace_id}/portfolios", json={"name": "Nope"}
            )
        ).status_code == 403

    async with authed_client(env["admin"]) as admin:
        # Workspace admins can edit/delete any goal or portfolio.
        renamed = await admin.patch(f"/api/v1/goals/{goal['id']}", json={"title": "Admin renamed"})
        assert renamed.status_code == 200, renamed.text
        assert (await admin.delete(f"/api/v1/goals/{goal['id']}")).status_code == 204
        assert (await admin.delete(f"/api/v1/portfolios/{portfolio['id']}")).status_code == 204

    async with authed_client(env["outsider"]) as outsider:
        # Non-members cannot even prove the workspace or resources exist.
        assert (await outsider.get(f"/api/v1/workspaces/{workspace_id}/goals")).status_code == 404
        assert (
            await outsider.get(f"/api/v1/workspaces/{workspace_id}/portfolios")
        ).status_code == 404
        assert (
            await outsider.get(f"/api/v1/workspaces/{workspace_id}/strategy-map")
        ).status_code == 404
        assert (await outsider.get(f"/api/v1/goals/{goal['id']}")).status_code == 404
        assert (await outsider.get(f"/api/v1/portfolios/{portfolio['id']}")).status_code == 404


# --- visibility-scoped rollups --------------------------------------------------


async def test_goal_progress_projects_tasks_and_hidden_privacy(authed_client, db_session) -> None:
    env = await _env(db_session, name="GoalRollup")
    workspace_id = env["workspace"].id
    project, hidden = env["project"], env["hidden"]
    async with authed_client(env["owner"]) as owner:
        t1 = await _task(owner, project, "done one", status_id=env["done"].id)
        t2 = await _task(owner, project, "open two", status_id=env["todo"].id)
        await _task(
            owner,
            project,
            "overdue three",
            status_id=env["todo"].id,
            due_date=(date.today() - timedelta(days=2)).isoformat(),
        )
        await _complete(db_session, t1["id"])
        h1 = await _task(owner, hidden, "hidden done", status_id=env["h_done"].id)
        await _complete(db_session, h1["id"])
        await _task(owner, hidden, "hidden open", status_id=env["h_todo"].id)

        goal = await _goal(
            owner,
            workspace_id,
            title="Projects rollup",
            progress_mode="projects",
            project_ids=[project.id, hidden.id],
        )
        assert goal["progress_mode"] == "projects"
        assert goal["linked_project_count"] == 2
        assert goal["progress_total"] == 5 and goal["progress_completed"] == 2
        assert goal["progress"] == 40
        assert {p["id"] for p in goal["linked_projects"]} == {project.id, hidden.id}
        alpha = next(p for p in goal["linked_projects"] if p["id"] == project.id)
        assert alpha["task_count"] == 3 and alpha["completed_tasks"] == 1
        assert alpha["open_tasks"] == 2 and alpha["overdue_tasks"] == 1
        assert alpha["completion_percent"] == 33
        assert alpha["health"] == "at_risk" or alpha["health"] == "off_track"
        # 1 overdue of 2 open = 50% => off_track.
        assert alpha["health"] == "off_track"

        # Task rollup over visible linked tasks only.
        task_goal = await _goal(
            owner,
            workspace_id,
            title="Task rollup",
            progress_mode="tasks",
            task_ids=[t1["id"], t2["id"], h1["id"]],
            project_ids=[],
        )
        assert task_goal["progress_total"] == 3 and task_goal["progress_completed"] == 2
        assert task_goal["progress"] == 67
        assert {t["id"] for t in task_goal["linked_tasks"]} == {
            t1["id"],
            t2["id"],
            h1["id"],
        }
        # Soft-deleted tasks drop out of the rollup.
        assert (await owner.delete(f"/api/v1/tasks/{t2['id']}")).status_code == 204
        refreshed = await owner.get(f"/api/v1/goals/{task_goal['id']}")
        assert refreshed.json()["progress_total"] == 2
        assert refreshed.json()["progress_completed"] == 2
        assert refreshed.json()["progress"] == 100

    async with authed_client(env["member"]) as member:
        # Member cannot see the hidden project: its links vanish from both
        # the response and the progress math, with no hidden-name leak.
        goal = await _goal(
            member,
            workspace_id,
            title="Member rollup",
            progress_mode="projects",
        )
        link1 = await member.put(f"/api/v1/goals/{goal['id']}/projects/{project.id}")
        assert link1.status_code == 200, link1.text
        # Member (not in hidden project) gets uniform 404 attempting to link.
        denied = await member.put(f"/api/v1/goals/{goal['id']}/projects/{hidden.id}")
        assert denied.status_code == 404
        missing = await member.put(f"/api/v1/goals/{goal['id']}/projects/999999")
        assert missing.status_code == 404
        assert error_identity(denied.json()) == error_identity(missing.json())

        member_goal = (await member.get(f"/api/v1/goals/{goal['id']}")).json()
        assert [p["id"] for p in member_goal["linked_projects"]] == [project.id]
        assert "Hidden" not in str(member_goal)
        # Task links hide existence: a task in the hidden project and a
        # nonexistent task id are the same 404 task_not_found shape.
        denied_hidden = await member.put(f"/api/v1/goals/{goal['id']}/tasks/{h1['id']}")
        missing_task = await member.put(f"/api/v1/goals/{goal['id']}/tasks/999999")
        assert denied_hidden.status_code == missing_task.status_code == 404
        assert error_identity(denied_hidden.json()) == error_identity(missing_task.json())

    async with authed_client(env["owner"]) as owner:
        shared_goal = await _goal(
            owner,
            workspace_id,
            title="Owner visible",
            progress_mode="projects",
            project_ids=[project.id, hidden.id],
        )
    async with authed_client(env["member"]) as member:
        seen = await member.get(f"/api/v1/goals/{shared_goal['id']}")
        assert seen.status_code == 200
        data = seen.json()
        assert [p["id"] for p in data["linked_projects"]] == [project.id]
        assert data["progress_total"] == 2  # member only sees visible live project tasks
        assert "Hidden" not in str(data)


async def test_goal_task_link_unlink_and_caps(authed_client, db_session) -> None:
    env = await _env(db_session, name="GoalLinks")
    async with authed_client(env["owner"]) as client:
        goal = await _goal(client, env["workspace"].id, title="Links")
        task = await _task(client, env["project"], "important")
        linked = await client.put(f"/api/v1/goals/{goal['id']}/tasks/{task['id']}")
        assert linked.status_code == 200, linked.text
        assert linked.json()["version"] == 2
        assert linked.json()["linked_task_count"] == 1
        assert linked.json()["linked_tasks"][0]["key"].startswith("GLS-")
        again = await client.put(f"/api/v1/goals/{goal['id']}/tasks/{task['id']}")
        assert again.status_code == 200 and again.json()["version"] == 2
        unlinked = await client.delete(f"/api/v1/goals/{goal['id']}/tasks/{task['id']}")
        assert unlinked.status_code == 204
        detail = await client.get(f"/api/v1/goals/{goal['id']}")
        assert detail.json()["linked_task_count"] == 0
        assert detail.json()["version"] == 3
        # Removing again is idempotent 204 and does not bump.
        assert (
            await client.delete(f"/api/v1/goals/{goal['id']}/tasks/{task['id']}")
        ).status_code == 204
        assert (await client.get(f"/api/v1/goals/{goal['id']}")).json()["version"] == 3
        # Cross-workspace project cannot be linked (uniform 404).
        other_ws = await create_workspace(db_session, name="Other")
        other_project = await create_project(
            db_session, other_ws, name="Elsewhere", key_prefix="OTH"
        )
        cross = await client.put(f"/api/v1/goals/{goal['id']}/projects/{other_project.id}")
        assert cross.status_code == 404
        # Also cannot link through another workspace's goal id.
        other_goal_resp = await client.get("/api/v1/goals/999999")
        assert other_goal_resp.status_code == 404
        # 51 project ids exceed the schema cap.
        too_many = await client.post(
            f"/api/v1/workspaces/{env['workspace'].id}/goals",
            json={"title": "Too many", "project_ids": list(range(1, 52))},
        )
        assert too_many.status_code == 422


# --- portfolios and health ------------------------------------------------------


async def test_portfolio_crud_and_health_rollup(authed_client, db_session) -> None:
    env = await _env(db_session, name="Portfolio")
    workspace_id = env["workspace"].id
    async with authed_client(env["owner"]) as client:
        # One project with no tasks => no_tasks; one all-done => on_track.
        p_ontrack, _b, todo, _d, done = await create_seeded_project(
            db_session, env["workspace"], name="On Track", key_prefix="ONX"
        )
        await add_project_member(db_session, p_ontrack, env["owner"], "owner")
        await add_project_member(db_session, p_ontrack, env["member"], "member")
        done_task = await _task(client, p_ontrack, "finished", status_id=done.id)
        await _complete(db_session, done_task["id"])
        await _task(client, p_ontrack, "also done", status_id=done.id)
        await db_session.execute(
            update(Task)
            .where(Task.project_id == p_ontrack.id, Task.title == "also done")
            .values(completed_at=datetime.now(UTC))
        )
        await db_session.commit()

        empty_portfolio = await _portfolio(client, workspace_id, name="Empty")
        assert empty_portfolio["health"] == "no_projects"
        assert empty_portfolio["project_count"] == 0
        assert empty_portfolio["can_write"] is True

        portfolio = await _portfolio(
            client,
            workspace_id,
            name="Strategy Book",
            project_ids=[p_ontrack.id],
        )
        assert portfolio["health"] == "on_track"
        assert portfolio["project_count"] == 1
        assert portfolio["task_count"] == 2 and portfolio["completed_tasks"] == 2
        assert portfolio["open_tasks"] == 0 and portfolio["overdue_tasks"] == 0
        assert portfolio["completion_percent"] == 100
        assert portfolio["projects"][0]["health"] == "on_track"

        # Alpha has an overdue task => at_risk (1/2 open overdue < 25%? 50% => off).
        await _task(
            client,
            env["project"],
            "late",
            status_id=env["todo"].id,
            due_date=(date.today() - timedelta(days=3)).isoformat(),
        )
        await _task(client, env["project"], "later", status_id=env["todo"].id)
        await _task(client, env["project"], "done", status_id=env["done"].id)
        linked = await client.put(
            f"/api/v1/portfolios/{portfolio['id']}/projects/{env['project'].id}"
        )
        assert linked.status_code == 200, linked.text
        assert linked.json()["version"] == 2
        # Idempotent relink no bump.
        had = await client.get(f"/api/v1/portfolios/{portfolio['id']}")
        assert had.json()["version"] == 2
        again = await client.put(
            f"/api/v1/portfolios/{portfolio['id']}/projects/{env['project'].id}"
        )
        assert again.status_code == 200 and again.json()["version"] == 2
        data = again.json()
        assert data["project_count"] == 2
        assert data["overdue_tasks"] == 1
        # At least one project off_track => portfolio off_track.
        assert data["projects"][0]["health"] == "off_track" or any(
            p["health"] == "off_track" for p in data["projects"]
        )
        assert data["health"] == "off_track"

        # Update with version conflict.
        renamed = await client.patch(
            f"/api/v1/portfolios/{portfolio['id']}",
            json={"name": "Book 2027", "description": "Top bets", "version": 2},
        )
        assert renamed.status_code == 200, renamed.text
        assert renamed.json()["version"] == 3
        stale = await client.patch(
            f"/api/v1/portfolios/{portfolio['id']}",
            json={"name": "Stale", "version": 2},
        )
        assert stale.status_code == 409 and stale.json()["code"] == "version_conflict"
        listed = await client.get(f"/api/v1/workspaces/{workspace_id}/portfolios")
        assert listed.status_code == 200
        assert "projects" not in listed.json()["items"][0]

        # Hidden project linked by owner is omitted for the member.
        hidden_add = await client.put(
            f"/api/v1/portfolios/{portfolio['id']}/projects/{env['hidden'].id}"
        )
        assert hidden_add.status_code == 200
    async with authed_client(env["member"]) as member:
        seen = (await member.get(f"/api/v1/portfolios/{portfolio['id']}")).json()
        assert {p["id"] for p in seen["projects"]} == {p_ontrack.id, env["project"].id}
        assert "Hidden" not in str(seen)
        # A member-owned portfolio cannot link the hidden project (uniform 404).
        own = await _portfolio(member, workspace_id, name="Member book")
        assert (
            await member.put(f"/api/v1/portfolios/{own['id']}/projects/{env['project'].id}")
        ).status_code == 200
        denied = await member.put(f"/api/v1/portfolios/{own['id']}/projects/{env['hidden'].id}")
        missing = await member.put(f"/api/v1/portfolios/{own['id']}/projects/999999")
        assert denied.status_code == missing.status_code == 404
        assert error_identity(denied.json()) == error_identity(missing.json())
    async with authed_client(env["owner"]) as owner:
        unlinked = await owner.delete(
            f"/api/v1/portfolios/{portfolio['id']}/projects/{env['project'].id}"
        )
        assert unlinked.status_code == 204
        deleted = await owner.delete(f"/api/v1/portfolios/{portfolio['id']}")
        assert deleted.status_code == 204
        assert (await owner.get(f"/api/v1/portfolios/{portfolio['id']}")).status_code == 404


# --- strategy map + dashboard integration --------------------------------------


async def test_strategy_map_and_dashboard_widgets(authed_client, db_session) -> None:
    env = await _env(db_session, name="Strategy")
    workspace_id = env["workspace"].id
    async with authed_client(env["owner"]) as client:
        objective = await _goal(
            client,
            workspace_id,
            title="Retention",
            progress_mode="projects",
            project_ids=[env["project"].id, env["hidden"].id],
        )
        await _goal(
            client,
            workspace_id,
            title="NRR 110%",
            kind="key_result",
            parent_goal_id=objective["id"],
            progress=60,
        )
        portfolio = await _portfolio(
            client, workspace_id, name="Core", project_ids=[env["project"].id]
        )
        strategy = await client.get(f"/api/v1/workspaces/{workspace_id}/strategy-map")
        assert strategy.status_code == 200, strategy.text
        body = strategy.json()
        assert body["workspace_id"] == workspace_id
        assert len(body["goals"]) == 2
        assert "linked_tasks" not in body["goals"][0]
        assert [p["id"] for p in body["portfolios"]] == [portfolio["id"]]

        dashboard = await client.post(
            f"/api/v1/workspaces/{workspace_id}/dashboards",
            json={
                "name": "Strategy report",
                "sharing": "workspace",
                "widgets": [
                    {"kind": "goal", "config": {"goal_id": objective["id"]}},
                    {"kind": "portfolio", "config": {"portfolio_id": portfolio["id"]}},
                ],
            },
        )
        assert dashboard.status_code == 201, dashboard.text
        dash = dashboard.json()
        assert dash["widgets"][0]["title"] == "Goal progress"
        assert dash["widgets"][1]["title"] == "Portfolio health"
        data = await client.get(f"/api/v1/dashboards/{dash['id']}/data")
        assert data.status_code == 200, data.text
        widgets = data.json()["widgets"]
        goal_widget = next(w for w in widgets if w["kind"] == "goal")
        portfolio_widget = next(w for w in widgets if w["kind"] == "portfolio")
        assert goal_widget["goal"]["id"] == objective["id"]
        assert goal_widget["goal"]["progress"] == objective["progress"]
        assert goal_widget["total"] == objective["progress"]
        assert portfolio_widget["portfolio"]["id"] == portfolio["id"]
        assert portfolio_widget["portfolio"]["health"] == "no_tasks"
        assert portfolio_widget["total"] == 0

        # Bad configs: unknown key, missing id, cross-workspace target.
        for bad in (
            {"kind": "goal", "config": {"goal_id": objective["id"], "extra": 1}},
            {"kind": "goal", "config": {}},
            {"kind": "goal", "config": {"goal_id": 999999}},
            {"kind": "goal", "config": {"goal_id": "1"}},
            {"kind": "portfolio", "config": {"portfolio_id": 999999}},
        ):
            response = await client.post(f"/api/v1/dashboards/{dash['id']}/widgets", json=bad)
            assert response.status_code == 422, (bad, response.text)

        other_ws = await create_workspace(db_session, name="Other Strategy")
        await add_workspace_member(db_session, other_ws, env["owner"], "owner")
        other_goal = await _goal(client, other_ws.id, title="Foreign")
        cross = await client.post(
            f"/api/v1/dashboards/{dash['id']}/widgets",
            json={"kind": "goal", "config": {"goal_id": other_goal["id"]}},
        )
        assert cross.status_code == 422, cross.text

        csv_all = await client.get(f"/api/v1/dashboards/{dash['id']}/export")
        assert csv_all.status_code == 200
        assert "Retention" in csv_all.text and "Strategy report" in csv_all.text
        assert "Core" in csv_all.text
        widget_id = goal_widget["widget_id"]
        csv_widget = await client.get(f"/api/v1/dashboards/{dash['id']}/widgets/{widget_id}/export")
        assert csv_widget.status_code == 200
        assert "Progress %" in csv_widget.text
    async with authed_client(env["member"]) as member:
        # Member sees only the visible project in the widget goal progress.
        data = (await member.get(f"/api/v1/dashboards/{dash['id']}/data")).json()
        goal_widget = next(w for w in data["widgets"] if w["kind"] == "goal")
        assert goal_widget["goal"]["linked_task_count"] == 0
        # Hidden link never leaks through the widget response.
        assert "Hidden" not in str(goal_widget)
