"""Cross-project "My Tasks" endpoint (mobile slice 0)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.models import Task
from tests.api_helpers import (
    add_project_member,
    add_workspace_member,
    create_seeded_project,
    create_task,
    create_user,
    create_workspace,
)


def _today():
    return datetime.now(UTC).date()


async def _set_task(db_session, task: Task, **fields) -> Task:
    for key, value in fields.items():
        setattr(task, key, value)
    await db_session.commit()
    await db_session.refresh(task)
    return task


async def _env(db_session):
    me = await create_user(db_session, "me-mytasks")
    other = await create_user(db_session, "other-mytasks")
    outsider = await create_user(db_session, "outsider-mytasks")

    ws = await create_workspace(db_session, name="MyTasks WS")
    for user, role in ((me, "member"), (other, "member")):
        await add_workspace_member(db_session, ws, user, role)

    project_a, _board_a, todo_a, doing_a, done_a = await create_seeded_project(
        db_session, ws, name="Project A", key_prefix="AAA"
    )
    project_b, _board_b, todo_b, _doing_b, done_b = await create_seeded_project(
        db_session, ws, name="Project B", key_prefix="BBB"
    )
    # Inaccessible project for me (me is not a member).
    project_c, _board_c, todo_c, _doing_c, _done_c = await create_seeded_project(
        db_session, ws, name="Project C", key_prefix="CCC"
    )

    for user, role in ((me, "member"), (other, "member")):
        await add_project_member(db_session, project_a, user, role)
        await add_project_member(db_session, project_b, user, role)
    await add_project_member(db_session, project_c, other, "member")

    return {
        "me": me,
        "other": other,
        "outsider": outsider,
        "ws": ws,
        "project_a": project_a,
        "project_b": project_b,
        "project_c": project_c,
        "todo_a": todo_a,
        "doing_a": doing_a,
        "done_a": done_a,
        "todo_b": todo_b,
        "done_b": done_b,
        "todo_c": todo_c,
    }


async def test_my_tasks_returns_only_assigned_visible_tasks(authed_client, db_session) -> None:
    env = await _env(db_session)
    mine_a = await create_task(
        db_session, env["project_a"], env["todo_a"], env["other"], number=1, title="Alpha mine"
    )
    await _set_task(db_session, mine_a, assignee_id=env["me"].id, due_date=_today())

    mine_b = await create_task(
        db_session, env["project_b"], env["todo_b"], env["other"], number=1, title="Beta mine"
    )
    await _set_task(db_session, mine_b, assignee_id=env["me"].id)

    # Assigned to someone else in an accessible project - must not appear.
    other_task = await create_task(
        db_session,
        env["project_a"],
        env["todo_a"],
        env["me"],
        number=2,
        title="Other person's task",
    )
    await _set_task(db_session, other_task, assignee_id=env["other"].id)

    # Assigned to me but in inaccessible project - must not appear.
    hidden = await create_task(
        db_session,
        env["project_c"],
        env["todo_c"],
        env["other"],
        number=1,
        title="Hidden project task",
    )
    await _set_task(db_session, hidden, assignee_id=env["me"].id)

    # Unassigned in accessible project - must not appear.
    await create_task(
        db_session, env["project_a"], env["todo_a"], env["me"], number=3, title="Unassigned"
    )

    async with authed_client(env["me"]) as client:
        res = await client.get("/api/v1/me/tasks")
        assert res.status_code == 200, res.text
        body = res.json()
        ids = [item["id"] for item in body["items"]]
        assert set(ids) == {mine_a.id, mine_b.id}
        # Stable sort: due date asc nulls last, then updated_at desc, id desc.
        assert body["items"][0]["id"] == mine_a.id
        assert body["items"][0]["key"] == "AAA-1"
        assert body["items"][0]["project_id"] == env["project_a"].id
        assert body["items"][1]["id"] == mine_b.id
        assert body["items"][1]["project_id"] == env["project_b"].id


async def test_my_tasks_filters_status_category_due_q_and_paging(authed_client, db_session) -> None:
    env = await _env(db_session)
    today = _today()
    overdue = await create_task(
        db_session, env["project_a"], env["todo_a"], env["other"], number=1, title="Fix login bug"
    )
    await _set_task(
        db_session, overdue, assignee_id=env["me"].id, due_date=today - timedelta(days=1)
    )

    today_task = await create_task(
        db_session, env["project_a"], env["doing_a"], env["other"], number=2, title="Ship feature"
    )
    await _set_task(db_session, today_task, assignee_id=env["me"].id, due_date=today)

    done_task = await create_task(
        db_session, env["project_b"], env["done_b"], env["other"], number=1, title="Old done"
    )
    await _set_task(
        db_session, done_task, assignee_id=env["me"].id, due_date=today - timedelta(days=2)
    )

    no_due = await create_task(
        db_session, env["project_b"], env["todo_b"], env["other"], number=2, title="Someday task"
    )
    await _set_task(db_session, no_due, assignee_id=env["me"].id, due_date=None)

    async with authed_client(env["me"]) as client:
        res = await client.get("/api/v1/me/tasks", params={"status_category": "todo"})
        assert res.status_code == 200
        assert {item["id"] for item in res.json()["items"]} == {overdue.id, no_due.id}

        res = await client.get("/api/v1/me/tasks", params={"status_category": "in_progress"})
        assert res.status_code == 200
        assert [item["id"] for item in res.json()["items"]] == [today_task.id]

        res = await client.get("/api/v1/me/tasks", params={"due": "overdue"})
        assert res.status_code == 200
        assert {item["id"] for item in res.json()["items"]} == {overdue.id, done_task.id}

        res = await client.get("/api/v1/me/tasks", params={"due": "today"})
        assert res.status_code == 200
        assert [item["id"] for item in res.json()["items"]] == [today_task.id]

        res = await client.get("/api/v1/me/tasks", params={"due": "none"})
        assert res.status_code == 200
        assert [item["id"] for item in res.json()["items"]] == [no_due.id]

        res = await client.get("/api/v1/me/tasks", params={"q": "login"})
        assert res.status_code == 200
        assert [item["id"] for item in res.json()["items"]] == [overdue.id]

        res = await client.get("/api/v1/me/tasks", params={"q": "BBB-2"})
        assert res.status_code == 200
        assert [item["id"] for item in res.json()["items"]] == [no_due.id]

        res = await client.get("/api/v1/me/tasks", params={"limit": 2, "offset": 0})
        assert res.status_code == 200
        page1 = res.json()["items"]
        assert len(page1) == 2
        res = await client.get("/api/v1/me/tasks", params={"limit": 2, "offset": 2})
        assert res.status_code == 200
        page2 = res.json()["items"]
        assert len(page2) == 2
        all_ids = [item["id"] for item in page1 + page2]
        assert len(set(all_ids)) == 4

        res = await client.get("/api/v1/me/tasks", params={"status_category": "bogus"})
        assert res.status_code == 422
        res = await client.get("/api/v1/me/tasks", params={"due": "bogus"})
        assert res.status_code == 422


async def test_my_tasks_includes_co_assignee(authed_client, db_session) -> None:
    env = await _env(db_session)
    task = await create_task(
        db_session, env["project_a"], env["todo_a"], env["other"], number=1, title="Co-assigned"
    )
    await _set_task(db_session, task, assignee_id=env["other"].id)

    async with authed_client(env["other"]) as client:
        res = await client.put(f"/api/v1/tasks/{task.id}/assignees/{env['me'].id}")
        assert res.status_code in (200, 201, 204), res.text

    async with authed_client(env["me"]) as client:
        res = await client.get("/api/v1/me/tasks")
        assert res.status_code == 200
        ids = [item["id"] for item in res.json()["items"]]
        assert task.id in ids


async def test_my_tasks_requires_auth(client) -> None:
    res = await client.get("/api/v1/me/tasks")
    assert res.status_code == 401


async def test_my_tasks_excludes_deleted_task_project_and_workspace(
    authed_client, db_session
) -> None:
    env = await _env(db_session)
    live = await create_task(
        db_session, env["project_a"], env["todo_a"], env["other"], number=1, title="Live"
    )
    await _set_task(db_session, live, assignee_id=env["me"].id)

    deleted_task = await create_task(
        db_session, env["project_a"], env["todo_a"], env["other"], number=2, title="Deleted task"
    )
    await _set_task(
        db_session, deleted_task, assignee_id=env["me"].id, deleted_at=datetime.now(UTC)
    )

    deleted_project_task = await create_task(
        db_session, env["project_b"], env["todo_b"], env["other"], number=1, title="Deleted project"
    )
    await _set_task(db_session, deleted_project_task, assignee_id=env["me"].id)
    env["project_b"].deleted_at = datetime.now(UTC)
    await db_session.commit()

    ws2 = await create_workspace(db_session, name="Deleted WS")
    await add_workspace_member(db_session, ws2, env["me"], "member")
    p3, _b3, t3, _d3, _done3 = await create_seeded_project(
        db_session, ws2, name="P3", key_prefix="CCC"
    )
    await add_project_member(db_session, p3, env["me"], "member")
    ws_task = await create_task(db_session, p3, t3, env["me"], number=1, title="WS deleted")
    await _set_task(db_session, ws_task, assignee_id=env["me"].id)
    ws2.deleted_at = datetime.now(UTC)
    await db_session.commit()

    async with authed_client(env["me"]) as client:
        res = await client.get("/api/v1/me/tasks")
        assert res.status_code == 200
        assert [item["id"] for item in res.json()["items"]] == [live.id]


async def test_my_tasks_due_week_boundary(authed_client, db_session) -> None:
    env = await _env(db_session)
    today = _today()
    in_window = await create_task(
        db_session, env["project_a"], env["todo_a"], env["other"], number=1, title="In week"
    )
    await _set_task(
        db_session, in_window, assignee_id=env["me"].id, due_date=today + timedelta(days=7)
    )
    out_window = await create_task(
        db_session, env["project_a"], env["todo_a"], env["other"], number=2, title="After week"
    )
    await _set_task(
        db_session, out_window, assignee_id=env["me"].id, due_date=today + timedelta(days=8)
    )
    before = await create_task(
        db_session, env["project_a"], env["todo_a"], env["other"], number=3, title="Before"
    )
    await _set_task(
        db_session, before, assignee_id=env["me"].id, due_date=today - timedelta(days=1)
    )

    async with authed_client(env["me"]) as client:
        res = await client.get("/api/v1/me/tasks", params={"due": "week"})
        assert res.status_code == 200
        assert [item["id"] for item in res.json()["items"]] == [in_window.id]
