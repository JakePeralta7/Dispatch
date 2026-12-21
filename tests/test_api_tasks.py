"""Task engine APIs: keys, CRUD, moves, subtasks, tags, watchers, relations."""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import event, func, select, text

from app.activity import record_activity
from app.events import InProcessEventBus
from app.models import (
    ActivityEvent,
    Comment,
    ProjectTaskSequence,
    Tag,
    Task,
)
from app.ordering import key_between
from tests.api_helpers import (
    add_project_member,
    add_workspace_member,
    create_board,
    create_project,
    create_seeded_project,
    create_sequence,
    create_status,
    create_user,
    create_workspace,
    error_fields,
)
from tests.api_helpers import create_task as create_task_row


def _today() -> date:
    return datetime.now(UTC).date()


def _doc(text: str) -> dict[str, object]:
    return {
        "root": {
            "type": "root",
            "children": [
                {
                    "type": "paragraph",
                    "children": [{"type": "text", "text": text}],
                }
            ],
        }
    }


async def _project_with_roles(db_session, *, name: str = "Tasks", prefix: str = "DSP"):
    owner = await create_user(db_session, f"owner-{name.lower()}")
    member = await create_user(db_session, f"member-{name.lower()}")
    viewer = await create_user(db_session, f"viewer-{name.lower()}")
    assignee = await create_user(db_session, f"assignee-{name.lower()}")
    # Project member WITHOUT a workspace membership row: effective project
    # access still counts for assignment/watch eligibility (Task 4 ruling).
    external = await create_user(db_session, f"external-{name.lower()}")
    outsider = await create_user(db_session, f"outsider-{name.lower()}")
    workspace = await create_workspace(db_session, name=name)
    for user, role in (
        (owner, "owner"),
        (member, "member"),
        (viewer, "viewer"),
        (assignee, "member"),
    ):
        await add_workspace_member(db_session, workspace, user, role)
    project, board, todo, doing, done = await create_seeded_project(
        db_session, workspace, name=f"{name} Project", key_prefix=prefix
    )
    for user, role in (
        (owner, "owner"),
        (member, "member"),
        (viewer, "viewer"),
        (assignee, "member"),
        (external, "member"),
    ):
        await add_project_member(db_session, project, user, role)
    return {
        "owner": owner,
        "member": member,
        "viewer": viewer,
        "assignee": assignee,
        "external": external,
        "outsider": outsider,
        "workspace": workspace,
        "project": project,
        "board": board,
        "todo": todo,
        "doing": doing,
        "done": done,
    }


async def _create(client, env, **fields) -> dict:
    fields.setdefault("title", "Task")
    response = await client.post(f"/api/v1/projects/{env['project'].id}/tasks", json=fields)
    assert response.status_code == 201, response.text
    return response.json()


async def _create_ok(client, env, title: str, **fields) -> dict:
    return await _create(client, env, title=title, **fields)


async def test_create_allocates_sequential_keys_never_reused_after_delete(
    authed_client, db_session
) -> None:
    env = await _project_with_roles(db_session)
    project = env["project"]
    async with authed_client(env["owner"]) as client:
        bodies = [await _create_ok(client, env, title) for title in ("Alpha", "Beta", "Gamma")]
        assert [body["key"] for body in bodies] == ["DSP-1", "DSP-2", "DSP-3"]
        assert [body["task_number"] for body in bodies] == [1, 2, 3]
        first = bodies[0]
        assert first["status"]["id"] == env["todo"].id
        assert first["status"]["name"] == "Todo"
        assert first["board_id"] == env["board"].id
        assert first["assignee"] is None and first["assignee_id"] is None
        assert first["version"] == 1
        assert first["parent_task_id"] is None
        assert first["subtask_total"] == 0 and first["subtask_done"] == 0
        assert first["description_text"] == ""
        assert first["creator_id"] == env["owner"].id
        positions = [body["position_key"] for body in bodies]
        assert positions == sorted(positions)

        described = await _create_ok(client, env, "Described", description_json=_doc("Hello world"))
        assert described["key"] == "DSP-4"
        assert described["description_text"] == "Hello world"
        assert described["description_json"] == _doc("Hello world")

        # Deleting DSP-2 must never free its number for reuse.
        assert (await client.delete(f"/api/v1/tasks/{bodies[1]['id']}")).status_code == 204
        after_delete = await _create_ok(client, env, "Delta")
        assert after_delete["key"] == "DSP-5"

        listed = await client.get(f"/api/v1/projects/{project.id}/tasks?parent_task_id=none")
        assert [item["key"] for item in listed.json()["items"]] == [
            "DSP-1",
            "DSP-3",
            "DSP-4",
            "DSP-5",
        ]

        activity = await client.get(f"/api/v1/tasks/{first['id']}/activity")
        entries = activity.json()["items"]
        assert [entry["verb"] for entry in entries] == ["task.created"]
        assert entries[0]["actor"]["username"] == env["owner"].username
        assert entries[0]["changes"] is None

    sequence = await db_session.get(ProjectTaskSequence, project.id)
    assert sequence is not None and sequence.next_number == 6


async def test_create_validation_matrix(authed_client, db_session) -> None:
    env = await _project_with_roles(db_session, name="Create Rules", prefix="CR")
    project, workspace = env["project"], env["workspace"]
    path = f"/api/v1/projects/{project.id}/tasks"
    other_project, other_board, other_todo, _d, _d2 = await create_seeded_project(
        db_session, workspace, name="Other Project", key_prefix="OTH"
    )
    second_board = await create_board(db_session, project, name="Second")

    async with authed_client(env["owner"]) as client:
        blank = await client.post(path, json={"title": "   "})
        assert blank.status_code == 422

        malformed = await client.post(
            path, json={"title": "X", "description_json": {"nope": {"type": "root"}}}
        )
        assert malformed.status_code == 422
        assert malformed.json()["code"] == "invalid_editor_json"
        assert "description_json" in error_fields(malformed.json())

        bad_status = await _create_raw(client, path, status_id=other_todo.id)
        assert bad_status.status_code == 422
        assert bad_status.json()["code"] == "invalid_status"

        bad_board = await _create_raw(client, path, board_id=other_board.id)
        assert bad_board.status_code == 422
        assert bad_board.json()["code"] == "invalid_board"

        on_second_board = await _create_ok(client, env, "Second board", board_id=second_board.id)
        assert on_second_board["board_id"] == second_board.id

        outsider_assignee = await _create_raw(client, path, assignee_id=env["outsider"].id)
        assert outsider_assignee.status_code == 422
        assert outsider_assignee.json()["code"] == "not_project_member"
        assert "assignee_id" in error_fields(outsider_assignee.json())

        missing_assignee = await _create_raw(client, path, assignee_id=999999)
        assert missing_assignee.status_code == 422
        assert missing_assignee.json()["code"] == "not_project_member"

        external = await _create_ok(
            client, env, "External assignee", assignee_id=env["external"].id
        )
        assert external["assignee"]["id"] == env["external"].id

        explicit_status = await _create_ok(
            client, env, "Doing", status_id=env["doing"].id, priority="urgent"
        )
        assert explicit_status["status"]["id"] == env["doing"].id
        assert explicit_status["priority"] == "urgent"

        bad_priority = await _create_raw(client, path, priority="loud")
        assert bad_priority.status_code == 422

    async with authed_client(env["viewer"]) as client:
        assert (await client.post(path, json={"title": "No"})).status_code == 403
    async with authed_client(env["outsider"]) as client:
        assert (await client.post(path, json={"title": "No"})).status_code == 404

    # A project with no statuses at all trips the (post-Task-4 impossible)
    # default-status guard instead of a 500.
    bare = await create_project(db_session, workspace, name="Bare", key_prefix="BARE")
    await create_board(db_session, bare, name="Board", is_default=True)
    await add_project_member(db_session, bare, env["owner"], "owner")
    await create_sequence(db_session, bare)
    async with authed_client(env["owner"]) as client:
        missing = await client.post(f"/api/v1/projects/{bare.id}/tasks", json={"title": "X"})
        assert missing.status_code == 422
        assert missing.json()["code"] == "no_default_status"


async def _create_raw(client, path: str, **fields):
    fields.setdefault("title", "Task")
    return await client.post(path, json=fields)


async def test_create_neighbours_subtasks_and_depth(authed_client, db_session) -> None:
    env = await _project_with_roles(db_session, name="Neighbours", prefix="NB")
    project = env["project"]
    async with authed_client(env["owner"]) as client:
        first = await _create_ok(client, env, "A")
        second = await _create_ok(client, env, "B")
        await _create_ok(client, env, "C")
        doing_task = await _create_ok(client, env, "Doing task", status_id=env["doing"].id)

        await _create_ok(
            client,
            env,
            "Middle",
            after_task_id=first["id"],
            before_task_id=second["id"],
        )
        titles = await _titles(client, project)
        assert titles == ["A", "Middle", "B", "C", "Doing task"]
        listed = await client.get(f"/api/v1/projects/{project.id}/tasks?parent_task_id=none")
        todo_titles = [
            item["title"] for item in listed.json()["items"] if item["status_id"] == env["todo"].id
        ]
        assert todo_titles == ["A", "Middle", "B", "C"]

        wrong_status = await _create_raw(
            client,
            f"/api/v1/projects/{project.id}/tasks",
            title="Bad",
            after_task_id=doing_task["id"],
        )
        assert wrong_status.status_code == 422
        assert wrong_status.json()["code"] == "invalid_position"

        reversed_order = await _create_raw(
            client,
            f"/api/v1/projects/{project.id}/tasks",
            title="Bad",
            after_task_id=second["id"],
            before_task_id=first["id"],
        )
        assert reversed_order.status_code == 422
        assert reversed_order.json()["code"] == "invalid_position"

        same_neighbour = await _create_raw(
            client,
            f"/api/v1/projects/{project.id}/tasks",
            title="Bad",
            after_task_id=first["id"],
            before_task_id=first["id"],
        )
        assert same_neighbour.status_code == 422

        missing_neighbour = await _create_raw(
            client,
            f"/api/v1/projects/{project.id}/tasks",
            title="Bad",
            before_task_id=999999,
        )
        assert missing_neighbour.status_code == 422

        # Omitted status_id means the project default status, subtasks
        # included (fix round 1: brief wins over parent-status inheritance).
        parent = await _create_ok(client, env, "Parent", status_id=env["doing"].id)
        subtask = await _create_ok(client, env, "Child", parent_task_id=parent["id"])
        assert subtask["parent_task_id"] == parent["id"]
        assert subtask["status"]["id"] == env["todo"].id
        assert subtask["completed_at"] is None

        detail = await client.get(f"/api/v1/tasks/{parent['id']}")
        body = detail.json()
        assert body["subtask_total"] == 1 and body["subtask_done"] == 0
        assert [item["id"] for item in body["subtasks"]] == [subtask["id"]]

        depth = await _create_raw(
            client,
            f"/api/v1/projects/{project.id}/tasks",
            title="Grandchild",
            parent_task_id=subtask["id"],
        )
        assert depth.status_code == 422
        assert depth.json()["code"] == "subtask_depth"

    other_project, _b, other_todo, _d, _d2 = await create_seeded_project(
        db_session, env["workspace"], name="Other Neighbours", key_prefix="ONB"
    )
    foreign = await create_task_row(db_session, other_project, other_todo, env["owner"])
    async with authed_client(env["owner"]) as client:
        wrong_parent = await _create_raw(
            client,
            f"/api/v1/projects/{project.id}/tasks",
            title="Bad parent",
            parent_task_id=foreign.id,
        )
        assert wrong_parent.status_code == 422
        assert wrong_parent.json()["code"] == "invalid_parent"

        # A deleted parent cannot accept new subtasks either.
        doomed = await _create_ok(client, env, "Doomed parent")
        assert (await client.delete(f"/api/v1/tasks/{doomed['id']}")).status_code == 204
        deleted_parent = await _create_raw(
            client,
            f"/api/v1/projects/{project.id}/tasks",
            title="Orphan-to-be",
            parent_task_id=doomed["id"],
        )
        assert deleted_parent.status_code == 422
        assert deleted_parent.json()["code"] == "invalid_parent"


async def test_subtask_under_done_parent_uses_default_status(authed_client, db_session) -> None:
    """Fix round 1 (Important 3): omitted status_id always means the project
    default status — a subtask under a Done parent is NOT born done."""
    env = await _project_with_roles(db_session, name="DoneParent", prefix="DP")
    async with authed_client(env["owner"]) as client:
        parent = await _create_ok(client, env, "Done parent", status_id=env["done"].id)
        assert parent["completed_at"] is not None
        subtask = await _create_ok(client, env, "Child", parent_task_id=parent["id"])
        assert subtask["parent_task_id"] == parent["id"]
        assert subtask["status"]["id"] == env["todo"].id
        assert subtask["status"]["category"] == "todo"
        assert subtask["completed_at"] is None


async def _titles(client, project) -> list[str]:
    listed = await client.get(f"/api/v1/projects/{project.id}/tasks?parent_task_id=none")
    return [item["title"] for item in listed.json()["items"]]


async def test_list_filters_ordering_and_pagination(authed_client, db_session) -> None:
    env = await _project_with_roles(db_session, name="Filters", prefix="FLT")
    project = env["project"]
    today = _today()
    async with authed_client(env["owner"]) as client:
        alpha = await _create_ok(
            client,
            env,
            "Alpha report",
            assignee_id=env["assignee"].id,
            due_date=(today - timedelta(days=1)).isoformat(),
        )
        beta = await _create_ok(client, env, "Beta", due_date=today.isoformat())
        await _create_ok(
            client,
            env,
            "Gamma",
            status_id=env["doing"].id,
            due_date=(today + timedelta(days=3)).isoformat(),
        )
        delta = await _create_ok(client, env, "Delta", status_id=env["done"].id)
        soon_far = await _create_ok(
            client,
            env,
            "Far future",
            due_date=(today + timedelta(days=8)).isoformat(),
        )
        child = await _create_ok(client, env, "Alpha child", parent_task_id=alpha["id"])

        base = f"/api/v1/projects/{project.id}/tasks"

        def titles_of(body) -> list[str]:
            return [item["title"] for item in body.json()["items"]]

        # Default order: status position, then task position key.
        all_items = (await client.get(base)).json()["items"]
        # The subtask appended at the end of the shared (project, status)
        # ordering pool, after "Far future".
        assert [item["title"] for item in all_items] == [
            "Alpha report",
            "Beta",
            "Far future",
            "Alpha child",
            "Gamma",
            "Delta",
        ]
        assert child["parent_task_id"] == alpha["id"]

        assert titles_of(await client.get(f"{base}?status_id={env['doing'].id}")) == ["Gamma"]
        assert titles_of(await client.get(f"{base}?assignee_id={env['assignee'].id}")) == [
            "Alpha report"
        ]
        top_level = titles_of(await client.get(f"{base}?parent_task_id=none"))
        assert "Alpha child" not in top_level and len(top_level) == 5
        assert titles_of(await client.get(f"{base}?parent_task_id={alpha['id']}")) == [
            "Alpha child"
        ]

        assert titles_of(await client.get(f"{base}?due=overdue")) == ["Alpha report"]
        assert titles_of(await client.get(f"{base}?due=today")) == ["Beta"]
        assert sorted(titles_of(await client.get(f"{base}?due=week"))) == [
            "Beta",
            "Gamma",
        ]
        assert sorted(titles_of(await client.get(f"{base}?due=none"))) == [
            "Alpha child",
            "Delta",
        ]
        assert "due_date" in delta and delta["due_date"] is None

        assert titles_of(await client.get(f"{base}?q=ALPHA")) == [
            "Alpha report",
            "Alpha child",
        ]
        key_hit = await client.get(f"{base}?q=FLT-{beta['task_number']}")
        assert [item["id"] for item in key_hit.json()["items"]] == [beta["id"]]
        assert (await client.get(f"{base}?q=zzz-no-hit")).json()["items"] == []

        page1 = titles_of(await client.get(f"{base}?limit=2&offset=0"))
        page2 = titles_of(await client.get(f"{base}?limit=2&offset=2"))
        page3 = titles_of(await client.get(f"{base}?limit=2&offset=4"))
        assert page1 + page2 + page3 == [item["title"] for item in all_items]
        clamped = await client.get(f"{base}?limit=1000")
        assert clamped.status_code == 200
        assert len(clamped.json()["items"]) == 6

        assert (await client.get(f"{base}?due=whenever")).status_code == 422
        assert (await client.get(f"{base}?assignee_id=abc")).status_code == 422
        assert soon_far["due_date"] == (today + timedelta(days=8)).isoformat()

    async with authed_client(env["assignee"]) as client:
        mine = await client.get(f"{base}?assignee_id=me")
        assert [item["title"] for item in mine.json()["items"]] == ["Alpha report"]
    async with authed_client(env["viewer"]) as client:
        assert (await client.get(base)).status_code == 200
    async with authed_client(env["outsider"]) as client:
        assert (await client.get(base)).status_code == 404


async def test_board_columns_payload(authed_client, db_session) -> None:
    env = await _project_with_roles(db_session, name="Columns", prefix="COL")
    project, board = env["project"], env["board"]
    doing = env["doing"]
    doing.wip_limit = 2
    await db_session.commit()
    second_board = await create_board(db_session, project, name="Second")

    async with authed_client(env["owner"]) as client:
        first = await _create_ok(client, env, "First")
        await _create_ok(client, env, "Second task")
        doing_task = await _create_ok(client, env, "Doing task", status_id=doing.id)
        child = await _create_ok(client, env, "Child", parent_task_id=first["id"])
        await _create_ok(client, env, "Other board", board_id=second_board.id)
        # Complete the subtask: rollups must show on the parent's card.
        completed = await client.patch(
            f"/api/v1/tasks/{child['id']}",
            json={"status_id": env["done"].id, "version": child["version"]},
        )
        assert completed.status_code == 200, completed.text

        path = f"/api/v1/projects/{project.id}/boards/{board.id}/columns"
        payload = await client.get(path)
        assert payload.status_code == 200
        body = payload.json()
        assert body["board_id"] == board.id and body["project_id"] == project.id
        assert [c["status"]["name"] for c in body["columns"]] == [
            "Todo",
            "In Progress",
            "Done",
        ]
        todo_col, doing_col, done_col = body["columns"]
        assert doing_col["wip_limit"] == 2 and doing_col["status"]["wip_limit"] == 2
        assert [t["title"] for t in todo_col["tasks"]] == ["First", "Second task"]
        assert todo_col["task_count"] == 2
        assert [t["id"] for t in doing_col["tasks"]] == [doing_task["id"]]
        assert done_col["task_count"] == 0 and done_col["tasks"] == []
        parent_card = todo_col["tasks"][0]
        assert parent_card["subtask_total"] == 1 and parent_card["subtask_done"] == 1
        assert parent_card["version"] == 1 and parent_card["key"].startswith("COL-")
        assert parent_card["watching"] is False

        other_columns = await client.get(
            f"/api/v1/projects/{project.id}/boards/{second_board.id}/columns"
        )
        other_titles = [t["title"] for c in other_columns.json()["columns"] for t in c["tasks"]]
        assert other_titles == ["Other board"]

        wrong_board = await client.get(f"/api/v1/projects/{project.id}/boards/999999/columns")
        assert wrong_board.status_code == 404

    async with authed_client(env["viewer"]) as client:
        assert (await client.get(path)).status_code == 200
    async with authed_client(env["outsider"]) as client:
        assert (await client.get(path)).status_code == 404


async def test_detail_payload_watchers_tags_relations(authed_client, db_session) -> None:
    env = await _project_with_roles(db_session, name="Detail", prefix="DET")
    async with authed_client(env["owner"]) as client:
        parent = await _create_ok(client, env, "Parent")
        done_child = await _create_ok(client, env, "Done child", parent_task_id=parent["id"])
        open_child = await _create_ok(client, env, "Open child", parent_task_id=parent["id"])
        await client.patch(
            f"/api/v1/tasks/{done_child['id']}",
            json={"status_id": env["done"].id, "version": done_child["version"]},
        )
        other = await _create_ok(client, env, "Other")

        tags = await client.get(f"/api/v1/workspaces/{env['workspace'].id}/tags")
        assert tags.status_code == 200
        made = await client.post(
            f"/api/v1/workspaces/{env['workspace'].id}/tags",
            json={"name": "bug", "color": "red"},
        )
        assert made.status_code == 201
        assert (
            await client.put(f"/api/v1/tasks/{parent['id']}/tags/{made.json()['id']}")
        ).status_code == 204
        assert (
            await client.put(f"/api/v1/tasks/{parent['id']}/watchers/{env['member'].id}")
        ).status_code == 204
        relation = await client.post(
            f"/api/v1/tasks/{parent['id']}/relations",
            json={"related_task_id": other["id"], "relation": "blocks"},
        )
        assert relation.status_code == 201

        detail = await client.get(f"/api/v1/tasks/{parent['id']}")
        assert detail.status_code == 200
        body = detail.json()
        assert body["key"] == parent["key"]
        assert body["subtask_total"] == 2 and body["subtask_done"] == 1
        assert [s["title"] for s in body["subtasks"]] == ["Done child", "Open child"]
        assert body["watcher_ids"] == [env["member"].id]
        assert [w["username"] for w in body["watchers"]] == [env["member"].username]
        assert [t["name"] for t in body["tags"]] == ["bug"]
        assert len(body["relations"]) == 1
        resolved = body["relations"][0]
        assert resolved["direction"] == "blocks"
        assert resolved["other_task_id"] == other["id"]
        assert resolved["other_key"] == other["key"]
        assert resolved["other_title"] == "Other"

        inverse = (await client.get(f"/api/v1/tasks/{other['id']}")).json()
        assert inverse["relations"][0]["direction"] == "blocked_by"
        assert inverse["relations"][0]["other_task_id"] == parent["id"]

        # Subtask ordering: the done child moved pools; detail still lists both.
        assert open_child["status_id"] == env["todo"].id

    async with authed_client(env["viewer"]) as client:
        assert (await client.get(f"/api/v1/tasks/{parent['id']}")).status_code == 200
    async with authed_client(env["outsider"]) as client:
        assert (await client.get(f"/api/v1/tasks/{parent['id']}")).status_code == 404
        assert (await client.get("/api/v1/tasks/999999")).status_code == 404


async def test_patch_fields_activity_and_version_conflict(authed_client, db_session) -> None:
    env = await _project_with_roles(db_session, name="Patching", prefix="PAT")
    async with authed_client(env["owner"]) as client:
        task = await _create_ok(client, env, "Original")
        patched = await client.patch(
            f"/api/v1/tasks/{task['id']}",
            json={
                "title": "Renamed",
                "priority": "high",
                "due_date": "2026-12-20",
                "estimate": 5,
                "custom_fields": {"size": "M"},
                "version": task["version"],
            },
        )
        assert patched.status_code == 200, patched.text
        body = patched.json()
        assert body["title"] == "Renamed" and body["version"] == 2
        assert body["custom_fields"] == {"size": "M"}

        activity = (await client.get(f"/api/v1/tasks/{task['id']}/activity")).json()["items"]
        change_entries = [e for e in activity if e["verb"] == "task.field_changed"]
        assert len(change_entries) == 1
        assert change_entries[0]["changes"] == {
            "title": ["Original", "Renamed"],
            "priority": ["none", "high"],
            "due_date": [None, "2026-12-20"],
            "estimate": [None, 5],
            "custom_fields": [None, {"size": "M"}],
        }

        described = await client.patch(
            f"/api/v1/tasks/{task['id']}",
            json={"description_json": _doc("SECRET-BODY-TEXT"), "version": body["version"]},
        )
        assert described.status_code == 200
        assert described.json()["description_text"] == "SECRET-BODY-TEXT"
        assert described.json()["version"] == 3
        activity = (await client.get(f"/api/v1/tasks/{task['id']}/activity")).json()["items"]
        assert activity[-1]["changes"] == {"description": True}
        assert "SECRET-BODY-TEXT" not in str([e["changes"] for e in activity])

        # No-op patch: no version bump, no activity row.
        before = len(activity)
        noop = await client.patch(
            f"/api/v1/tasks/{task['id']}",
            json={"title": "Renamed", "version": described.json()["version"]},
        )
        assert noop.status_code == 200 and noop.json()["version"] == 3
        after_activity = (await client.get(f"/api/v1/tasks/{task['id']}/activity")).json()["items"]
        assert len(after_activity) == before

        stale = await client.patch(
            f"/api/v1/tasks/{task['id']}", json={"title": "Nope", "version": 1}
        )
        assert stale.status_code == 409
        assert stale.json()["code"] == "version_conflict"
        assert "3" in stale.json()["detail"]
        assert "version" in error_fields(stale.json())

        fresh = await client.patch(
            f"/api/v1/tasks/{task['id']}", json={"title": "Fresh", "version": 3}
        )
        assert fresh.status_code == 200 and fresh.json()["version"] == 4

        null_title = await client.patch(
            f"/api/v1/tasks/{task['id']}",
            json={"title": None, "version": fresh.json()["version"]},
        )
        assert null_title.status_code == 422

        bad_assignee = await client.patch(
            f"/api/v1/tasks/{task['id']}",
            json={"assignee_id": env["outsider"].id, "version": fresh.json()["version"]},
        )
        assert bad_assignee.status_code == 422
        assert bad_assignee.json()["code"] == "not_project_member"

        assigned = await client.patch(
            f"/api/v1/tasks/{task['id']}",
            json={"assignee_id": env["external"].id, "version": fresh.json()["version"]},
        )
        assert assigned.status_code == 200
        assert assigned.json()["assignee"]["username"] == env["external"].username
        cleared = await client.patch(
            f"/api/v1/tasks/{task['id']}",
            json={"assignee_id": None, "version": assigned.json()["version"]},
        )
        assert cleared.status_code == 200 and cleared.json()["assignee"] is None

        other_project, _b, other_todo, _d, _d2 = await create_seeded_project(
            db_session, env["workspace"], name="Patch Other", key_prefix="PO"
        )
        bad_status = await client.patch(
            f"/api/v1/tasks/{task['id']}",
            json={"status_id": other_todo.id, "version": cleared.json()["version"]},
        )
        assert bad_status.status_code == 422
        assert bad_status.json()["code"] == "invalid_status"

    async with authed_client(env["viewer"]) as client:
        assert (
            await client.patch(
                f"/api/v1/tasks/{task['id']}",
                json={"title": "X", "version": cleared.json()["version"]},
            )
        ).status_code == 403
    async with authed_client(env["outsider"]) as client:
        assert (
            await client.patch(
                f"/api/v1/tasks/{task['id']}",
                json={"title": "X", "version": cleared.json()["version"]},
            )
        ).status_code == 404


async def test_patch_and_move_require_current_version(authed_client, db_session) -> None:
    env = await _project_with_roles(db_session, name="RequiredVersion", prefix="REQ")
    async with authed_client(env["owner"]) as client:
        task = await _create_ok(client, env, "Guarded")
        assert task["version"] == 1

        # Version-less and null-version patches fail closed (409), unchanged.
        for payload in ({"title": "Nope"}, {"title": "Nope", "version": None}):
            rejected = await client.patch(f"/api/v1/tasks/{task['id']}", json=payload)
            assert rejected.status_code == 409, rejected.text
            assert rejected.json()["code"] == "version_conflict"
            assert "version" in error_fields(rejected.json())

        # Correct current version succeeds and bumps.
        patched = await client.patch(
            f"/api/v1/tasks/{task['id']}",
            json={"title": "Guarded v2", "version": task["version"]},
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["version"] == 2

        # Stale version still conflicts.
        stale = await client.patch(
            f"/api/v1/tasks/{task['id']}",
            json={"title": "Stale", "version": task["version"]},
        )
        assert stale.status_code == 409
        assert stale.json()["code"] == "version_conflict"

        # Version-less and null-version moves fail closed (409), unchanged.
        for payload in (
            {"status_id": env["doing"].id},
            {"status_id": env["doing"].id, "version": None},
        ):
            rejected = await client.post(f"/api/v1/tasks/{task['id']}/move", json=payload)
            assert rejected.status_code == 409, rejected.text
            assert rejected.json()["code"] == "version_conflict"
            assert "version" in error_fields(rejected.json())

        current = (await client.get(f"/api/v1/tasks/{task['id']}")).json()
        assert current["title"] == "Guarded v2" and current["version"] == 2
        assert current["status_id"] == env["todo"].id

        # Correct current version moves and bumps.
        moved = await client.post(
            f"/api/v1/tasks/{task['id']}/move",
            json={"status_id": env["doing"].id, "version": current["version"]},
        )
        assert moved.status_code == 200, moved.text
        assert moved.json()["version"] == 3


async def test_patch_status_completed_at_transitions(authed_client, db_session) -> None:
    env = await _project_with_roles(db_session, name="Completion", prefix="CMP")
    done_two = await create_status(db_session, env["project"], name="Done Two", category="done")
    async with authed_client(env["owner"]) as client:
        task = await _create_ok(client, env, "Finish me")
        assert task["completed_at"] is None

        done = await client.patch(
            f"/api/v1/tasks/{task['id']}",
            json={"status_id": env["done"].id, "version": task["version"]},
        )
        assert done.status_code == 200
        completed_at = done.json()["completed_at"]
        assert completed_at is not None

        # Moving between done statuses keeps the original completion time.
        done_two_move = await client.patch(
            f"/api/v1/tasks/{task['id']}",
            json={"status_id": done_two.id, "version": done.json()["version"]},
        )
        assert done_two_move.json()["completed_at"] == completed_at

        # Leaving done clears it.
        reopened = await client.patch(
            f"/api/v1/tasks/{task['id']}",
            json={"status_id": env["todo"].id, "version": done_two_move.json()["version"]},
        )
        assert reopened.json()["completed_at"] is None

        # Creating directly in a done status stamps completion.
        born_done = await _create_ok(client, env, "Born done", status_id=env["done"].id)
        assert born_done["completed_at"] is not None


async def test_move_endpoint_transitions_and_validation(authed_client, db_session) -> None:
    env = await _project_with_roles(db_session, name="Moves", prefix="MOV")
    project = env["project"]
    done_two = await create_status(db_session, project, name="Done Two", category="done")
    async with authed_client(env["owner"]) as client:
        first = await _create_ok(client, env, "A")
        second = await _create_ok(client, env, "B")
        third = await _create_ok(client, env, "C")
        child = await _create_ok(client, env, "Child", parent_task_id=first["id"])

        # Position-only move to the head of the same status.
        head = await client.post(
            f"/api/v1/tasks/{third['id']}/move",
            json={
                "status_id": env["todo"].id,
                "before_task_id": first["id"],
                "version": third["version"],
            },
        )
        assert head.status_code == 200, head.text
        assert head.json()["version"] == 2
        assert await _titles(client, project) == ["C", "A", "B"]
        activity = (await client.get(f"/api/v1/tasks/{third['id']}/activity")).json()["items"]
        assert activity[-1]["verb"] == "task.moved"
        assert activity[-1]["changes"] == {
            "from_status_id": env["todo"].id,
            "to_status_id": env["todo"].id,
        }

        # Cross-status move appends and stamps completion.
        done = await client.post(
            f"/api/v1/tasks/{first['id']}/move",
            json={"status_id": env["done"].id, "version": 1},
        )
        assert done.status_code == 200, done.text
        completed_at = done.json()["completed_at"]
        assert completed_at is not None
        assert done.json()["version"] == 2

        # Within-done move keeps the original completion time.
        done_two_move = await client.post(
            f"/api/v1/tasks/{first['id']}/move",
            json={"status_id": done_two.id, "version": 2},
        )
        assert done_two_move.json()["completed_at"] == completed_at

        # Stale version loses.
        stale = await client.post(
            f"/api/v1/tasks/{first['id']}/move",
            json={"status_id": env["todo"].id, "version": 1},
        )
        assert stale.status_code == 409
        assert stale.json()["code"] == "version_conflict"
        assert "3" in stale.json()["detail"]

        # Leaving done clears completion.
        back = await client.post(
            f"/api/v1/tasks/{first['id']}/move",
            json={"status_id": env["todo"].id, "version": 3},
        )
        assert back.json()["completed_at"] is None

        # Neighbour validation: subtasks, wrong status, self, reversed order.
        subtask_neighbour = await client.post(
            f"/api/v1/tasks/{second['id']}/move",
            json={
                "status_id": env["todo"].id,
                "before_task_id": child["id"],
                "version": second["version"],
            },
        )
        assert subtask_neighbour.status_code == 422
        assert subtask_neighbour.json()["code"] == "invalid_position"

        wrong_status = await client.post(
            f"/api/v1/tasks/{second['id']}/move",
            json={
                "status_id": env["done"].id,
                "before_task_id": third["id"],
                "version": second["version"],
            },
        )
        assert wrong_status.status_code == 422
        assert wrong_status.json()["code"] == "invalid_position"

        self_neighbour = await client.post(
            f"/api/v1/tasks/{second['id']}/move",
            json={
                "status_id": env["todo"].id,
                "after_task_id": second["id"],
                "version": second["version"],
            },
        )
        assert self_neighbour.status_code == 422

        # Current Todo order is C (head), B, A (returned last): naming A as
        # the predecessor and C as the successor is genuinely reversed.
        reversed_order = await client.post(
            f"/api/v1/tasks/{second['id']}/move",
            json={
                "status_id": env["todo"].id,
                "after_task_id": first["id"],
                "before_task_id": third["id"],
                "version": second["version"],
            },
        )
        assert reversed_order.status_code == 422

        # Explicit between-neighbours placement lands exactly there.
        placed = await client.post(
            f"/api/v1/tasks/{second['id']}/move",
            json={
                "status_id": env["todo"].id,
                "after_task_id": first["id"],
                "version": second["version"],
            },
        )
        assert placed.status_code == 200, placed.text
        todo_titles = [
            item["title"]
            for item in (await _top_level(client, project)).json()["items"]
            if item["status_id"] == env["todo"].id
        ]
        assert todo_titles.index("B") > todo_titles.index("A")

    async with authed_client(env["viewer"]) as client:
        denied = await client.post(
            f"/api/v1/tasks/{second['id']}/move",
            json={"status_id": env["todo"].id, "version": placed.json()["version"]},
        )
        assert denied.status_code == 403
    async with authed_client(env["outsider"]) as client:
        denied = await client.post(
            f"/api/v1/tasks/{second['id']}/move",
            json={"status_id": env["todo"].id, "version": placed.json()["version"]},
        )
        assert denied.status_code == 404


async def _top_level(client, project):
    return await client.get(f"/api/v1/projects/{project.id}/tasks?parent_task_id=none")


async def test_delete_restore_and_subtask_orphan_rule(authed_client, db_session) -> None:
    env = await _project_with_roles(db_session, name="DeleteRestore", prefix="DEL")
    project = env["project"]
    async with authed_client(env["member"]) as client:
        parent = await _create_ok(client, env, "Parent")
        child = await _create_ok(client, env, "Child", parent_task_id=parent["id"])
        sibling = await _create_ok(client, env, "Sibling")

        assert (await client.delete(f"/api/v1/tasks/{parent['id']}")).status_code == 204
        assert (await client.get(f"/api/v1/tasks/{parent['id']}")).status_code == 404
        # Orphan rule: the subtask row survives, but is unreachable via parent.
        assert (await client.get(f"/api/v1/tasks/{child['id']}")).status_code == 404
        listed_ids = [
            item["id"]
            for item in (await client.get(f"/api/v1/projects/{project.id}/tasks")).json()["items"]
        ]
        assert parent["id"] not in listed_ids and child["id"] not in listed_ids
        assert sibling["id"] in listed_ids

        row = await db_session.get(Task, child["id"])
        assert row is not None and row.deleted_at is None  # not cascade-deleted

        # Second delete reads as gone; subtask restore is blocked by the parent.
        assert (await client.delete(f"/api/v1/tasks/{parent['id']}")).status_code == 404
        blocked = await client.post(f"/api/v1/tasks/{child['id']}/restore")
        assert blocked.status_code == 409
        assert blocked.json()["code"] == "not_deleted"

        restored = await client.post(f"/api/v1/tasks/{parent['id']}/restore")
        assert restored.status_code == 200, restored.text
        assert (await client.get(f"/api/v1/tasks/{child['id']}")).status_code == 200

        live_restore = await client.post(f"/api/v1/tasks/{sibling['id']}/restore")
        assert live_restore.status_code == 409
        assert live_restore.json()["code"] == "not_deleted"

        # Delete the child itself, then confirm its restore is parent-blocked
        # only while the parent is gone; here the parent is live, so it works.
        assert (await client.delete(f"/api/v1/tasks/{child['id']}")).status_code == 204
        assert (await client.post(f"/api/v1/tasks/{child['id']}/restore")).status_code == 200

        verbs = [
            entry["verb"]
            for entry in (await client.get(f"/api/v1/tasks/{parent['id']}/activity")).json()[
                "items"
            ]
        ]
        assert verbs == ["task.created", "task.deleted", "task.restored"]

    async with authed_client(env["viewer"]) as client:
        assert (await client.delete(f"/api/v1/tasks/{sibling['id']}")).status_code == 403
        assert (await client.post(f"/api/v1/tasks/{parent['id']}/restore")).status_code == 403
    async with authed_client(env["outsider"]) as client:
        assert (await client.delete(f"/api/v1/tasks/{sibling['id']}")).status_code == 404
        assert (await client.post(f"/api/v1/tasks/{parent['id']}/restore")).status_code == 404


async def test_restore_subtask_blocked_while_parent_deleted(authed_client, db_session) -> None:
    env = await _project_with_roles(db_session, name="RestoreBlock", prefix="RBK")
    async with authed_client(env["member"]) as client:
        parent = await _create_ok(client, env, "Parent")
        child = await _create_ok(client, env, "Child", parent_task_id=parent["id"])
        assert (await client.delete(f"/api/v1/tasks/{child['id']}")).status_code == 204
        assert (await client.delete(f"/api/v1/tasks/{parent['id']}")).status_code == 204
        blocked = await client.post(f"/api/v1/tasks/{child['id']}/restore")
        assert blocked.status_code == 409
        assert blocked.json()["code"] == "parent_deleted"
        assert (await client.post(f"/api/v1/tasks/{parent['id']}/restore")).status_code == 200
        assert (await client.post(f"/api/v1/tasks/{child['id']}/restore")).status_code == 200


async def test_duplicate_copies_fields_excludes_comments(authed_client, db_session) -> None:
    env = await _project_with_roles(db_session, name="Duplicate", prefix="DUP")
    async with authed_client(env["owner"]) as client:
        source = await _create_ok(
            client,
            env,
            "Source",
            description_json=_doc("Body copy me"),
            priority="high",
            assignee_id=env["assignee"].id,
            due_date="2026-12-24",
            estimate=3,
            custom_fields={"team": "core"},
        )
        await _create_ok(client, env, "Source child", parent_task_id=source["id"])
        db_session.add(
            Comment(
                task_id=source["id"],
                author_id=env["owner"].id,
                body_json=_doc("secret comment"),
                body_text="secret comment",
            )
        )
        await db_session.commit()

        async with authed_client(env["member"]) as member_client:
            copied = await member_client.post(f"/api/v1/tasks/{source['id']}/duplicate")
        assert copied.status_code == 201, copied.text
        body = copied.json()
        assert body["title"] == "Source (copy)"
        assert body["key"] != source["key"]
        assert body["description_text"] == "Body copy me"
        assert body["priority"] == "high"
        assert body["assignee_id"] == env["assignee"].id
        assert body["due_date"] == "2026-12-24" and body["estimate"] == 3
        assert body["custom_fields"] == {"team": "core"}
        assert body["creator_id"] == env["member"].id
        assert body["subtask_total"] == 0

        copy_comments = await db_session.scalar(
            select(func.count()).where(Comment.task_id == body["id"])
        )
        source_comments = await db_session.scalar(
            select(func.count()).where(Comment.task_id == source["id"])
        )
        assert copy_comments == 0 and source_comments == 1

        detail = (await client.get(f"/api/v1/tasks/{body['id']}")).json()
        assert detail["subtasks"] == []
        activity = (await client.get(f"/api/v1/tasks/{body['id']}/activity")).json()["items"]
        assert [e["verb"] for e in activity] == ["task.created"]
        assert activity[0]["changes"] == {"duplicate_of": source["id"]}

        assert (await client.delete(f"/api/v1/tasks/{source['id']}")).status_code == 204
        assert (await client.post(f"/api/v1/tasks/{source['id']}/duplicate")).status_code == 404

    async with authed_client(env["viewer"]) as client:
        assert (await client.post(f"/api/v1/tasks/{body['id']}/duplicate")).status_code == 403
    async with authed_client(env["outsider"]) as client:
        assert (await client.post(f"/api/v1/tasks/{body['id']}/duplicate")).status_code == 404


async def test_tags_workspace_and_task_attach_detach(authed_client, db_session) -> None:
    env = await _project_with_roles(db_session, name="Tags", prefix="TAG")
    workspace = env["workspace"]
    tags_path = f"/api/v1/workspaces/{workspace.id}/tags"
    async with authed_client(env["owner"]) as client:
        task = await _create_ok(client, env, "Tagged")
        assert (await client.get(tags_path)).json()["items"] == []
        made = await client.post(tags_path, json={"name": "bug", "color": "red"})
        assert made.status_code == 201
        tag_id = made.json()["id"]
        assert made.json()["workspace_id"] == workspace.id

        duplicate = await client.post(tags_path, json={"name": "bug"})
        assert duplicate.status_code == 409
        assert duplicate.json()["code"] == "tag_exists"

        assert (await client.put(f"/api/v1/tasks/{task['id']}/tags/{tag_id}")).status_code == 204
        assert (await client.put(f"/api/v1/tasks/{task['id']}/tags/{tag_id}")).status_code == 204
        detail = (await client.get(f"/api/v1/tasks/{task['id']}")).json()
        assert [t["name"] for t in detail["tags"]] == ["bug"]

        assert (await client.delete(f"/api/v1/tasks/{task['id']}/tags/{tag_id}")).status_code == 204
        assert (await client.delete(f"/api/v1/tasks/{task['id']}/tags/{tag_id}")).status_code == 204
        detail = (await client.get(f"/api/v1/tasks/{task['id']}")).json()
        assert detail["tags"] == []
        assert (await client.put(f"/api/v1/tasks/{task['id']}/tags/999999")).status_code == 404

    other_workspace = await create_workspace(db_session, name="Tag Other")
    foreign_tag = Tag(workspace_id=other_workspace.id, name="foreign")
    db_session.add(foreign_tag)
    await db_session.commit()
    async with authed_client(env["member"]) as client:
        foreign = await client.put(f"/api/v1/tasks/{task['id']}/tags/{foreign_tag.id}")
        assert foreign.status_code == 404

    async with authed_client(env["viewer"]) as client:
        assert (await client.put(f"/api/v1/tasks/{task['id']}/tags/{tag_id}")).status_code == 403
        assert (await client.post(tags_path, json={"name": "viewer tag"})).status_code == 403
    async with authed_client(env["outsider"]) as client:
        assert (await client.get(tags_path)).status_code == 404
        assert (await client.put(f"/api/v1/tasks/{task['id']}/tags/{tag_id}")).status_code == 404
    # Project membership without workspace membership cannot see workspace tags.
    async with authed_client(env["external"]) as client:
        assert (await client.get(tags_path)).status_code == 404


async def test_watchers_self_admin_and_eligibility(authed_client, db_session) -> None:
    env = await _project_with_roles(db_session, name="Watchers", prefix="WAT")
    async with authed_client(env["owner"]) as client:
        task = await _create_ok(client, env, "Watched")
        board = env["board"]
        columns_path = f"/api/v1/projects/{env['project'].id}/boards/{board.id}/columns"

    async with authed_client(env["member"]) as client:
        assert (
            await client.put(f"/api/v1/tasks/{task['id']}/watchers/{env['member'].id}")
        ).status_code == 204
        assert (
            await client.put(f"/api/v1/tasks/{task['id']}/watchers/{env['member'].id}")
        ).status_code == 204
        detail = (await client.get(f"/api/v1/tasks/{task['id']}")).json()
        assert detail["watcher_ids"] == [env["member"].id]
        watching_card = [
            t
            for c in (await client.get(columns_path)).json()["columns"]
            for t in c["tasks"]
            if t["id"] == task["id"]
        ][0]
        assert watching_card["watching"] is True
        # Members cannot add other people.
        assert (
            await client.put(f"/api/v1/tasks/{task['id']}/watchers/{env['owner'].id}")
        ).status_code == 403

    async with authed_client(env["viewer"]) as client:
        # Self-watch is allowed for viewers (personal subscription, not an edit).
        assert (
            await client.put(f"/api/v1/tasks/{task['id']}/watchers/{env['viewer'].id}")
        ).status_code == 204

    async with authed_client(env["owner"]) as client:
        assert (
            await client.put(f"/api/v1/tasks/{task['id']}/watchers/{env['assignee'].id}")
        ).status_code == 204
        outsider_watch = await client.put(
            f"/api/v1/tasks/{task['id']}/watchers/{env['outsider'].id}"
        )
        assert outsider_watch.status_code == 422
        assert outsider_watch.json()["code"] == "not_project_member"
        missing = await client.put(f"/api/v1/tasks/{task['id']}/watchers/999999")
        assert missing.status_code == 422
        assert missing.json()["code"] == "not_project_member"
        detail = (await client.get(f"/api/v1/tasks/{task['id']}")).json()
        assert env["assignee"].id in detail["watcher_ids"]

    async with authed_client(env["member"]) as client:
        assert (
            await client.delete(f"/api/v1/tasks/{task['id']}/watchers/{env['owner'].id}")
        ).status_code == 403
        assert (
            await client.delete(f"/api/v1/tasks/{task['id']}/watchers/{env['member'].id}")
        ).status_code == 204
        assert (
            await client.delete(f"/api/v1/tasks/{task['id']}/watchers/{env['member'].id}")
        ).status_code == 204

    async with authed_client(env["outsider"]) as client:
        assert (
            await client.put(f"/api/v1/tasks/{task['id']}/watchers/{env['outsider'].id}")
        ).status_code == 404


async def test_relations_crud_and_validation(authed_client, db_session) -> None:
    env = await _project_with_roles(db_session, name="Relations", prefix="REL")
    other_project, _b, other_todo, _d, _d2 = await create_seeded_project(
        db_session, env["workspace"], name="Relations Other", key_prefix="RO"
    )
    foreign = await create_task_row(db_session, other_project, other_todo, env["owner"])
    async with authed_client(env["owner"]) as client:
        first = await _create_ok(client, env, "First")
        second = await _create_ok(client, env, "Second")
        third = await _create_ok(client, env, "Third")

        made = await client.post(
            f"/api/v1/tasks/{first['id']}/relations",
            json={"related_task_id": second["id"], "relation": "blocks"},
        )
        assert made.status_code == 201, made.text
        relation_id = made.json()["id"]
        assert made.json()["direction"] == "blocks"
        assert made.json()["other_task_id"] == second["id"]

        duplicate = await client.post(
            f"/api/v1/tasks/{first['id']}/relations",
            json={"related_task_id": second["id"], "relation": "blocks"},
        )
        assert duplicate.status_code == 409
        assert duplicate.json()["code"] == "relation_exists"

        related = await client.post(
            f"/api/v1/tasks/{first['id']}/relations",
            json={"related_task_id": third["id"], "relation": "related"},
        )
        assert related.status_code == 201
        reverse_related = await client.post(
            f"/api/v1/tasks/{third['id']}/relations",
            json={"related_task_id": first["id"], "relation": "related"},
        )
        assert reverse_related.status_code == 409

        self_relation = await client.post(
            f"/api/v1/tasks/{first['id']}/relations",
            json={"related_task_id": first["id"], "relation": "related"},
        )
        assert self_relation.status_code == 422
        assert self_relation.json()["code"] == "invalid_related_task"

        foreign_relation = await client.post(
            f"/api/v1/tasks/{first['id']}/relations",
            json={"related_task_id": foreign.id, "relation": "blocks"},
        )
        assert foreign_relation.status_code == 422
        assert foreign_relation.json()["code"] == "invalid_related_task"

        missing_relation = await client.post(
            f"/api/v1/tasks/{first['id']}/relations",
            json={"related_task_id": 999999, "relation": "blocks"},
        )
        assert missing_relation.status_code == 422

        bad_direction = await client.post(
            f"/api/v1/tasks/{first['id']}/relations",
            json={"related_task_id": second["id"], "relation": "blocked_by"},
        )
        assert bad_direction.status_code == 422

        doomed = await _create_ok(client, env, "Doomed")
        assert (await client.delete(f"/api/v1/tasks/{doomed['id']}")).status_code == 204
        deleted_relation = await client.post(
            f"/api/v1/tasks/{first['id']}/relations",
            json={"related_task_id": doomed["id"], "relation": "blocks"},
        )
        assert deleted_relation.status_code == 422

        # Deleting from the target side removes the stored row.
        assert (
            await client.delete(f"/api/v1/tasks/{second['id']}/relations/{relation_id}")
        ).status_code == 204
        assert (await client.get(f"/api/v1/tasks/{first['id']}")).json()["relations"] == [
            r
            for r in (await client.get(f"/api/v1/tasks/{first['id']}")).json()["relations"]
            if r["other_task_id"] == third["id"]
        ]
        assert (
            await client.delete(f"/api/v1/tasks/{first['id']}/relations/{relation_id}")
        ).status_code == 404
        assert (
            await client.delete(f"/api/v1/tasks/{third['id']}/relations/999999")
        ).status_code == 404

    async with authed_client(env["viewer"]) as client:
        assert (
            await client.post(
                f"/api/v1/tasks/{first['id']}/relations",
                json={"related_task_id": second["id"], "relation": "blocks"},
            )
        ).status_code == 403
    async with authed_client(env["outsider"]) as client:
        assert (
            await client.post(
                f"/api/v1/tasks/{first['id']}/relations",
                json={"related_task_id": second["id"], "relation": "blocks"},
            )
        ).status_code == 404


async def test_activity_reads_cursor_and_actor(authed_client, db_session) -> None:
    env = await _project_with_roles(db_session, name="Activity", prefix="ACT")
    project = env["project"]
    async with authed_client(env["owner"]) as client:
        task = await _create_ok(client, env, "Tracked")
        other = await _create_ok(client, env, "Other tracked")
    async with authed_client(env["member"]) as client:
        patched_tracked = await client.patch(
            f"/api/v1/tasks/{task['id']}",
            json={"title": "Tracked v2", "version": task["version"]},
        )
        await client.post(
            f"/api/v1/tasks/{task['id']}/move",
            json={"status_id": env["doing"].id, "version": patched_tracked.json()["version"]},
        )
        await client.delete(f"/api/v1/tasks/{task['id']}")
        await client.post(f"/api/v1/tasks/{task['id']}/restore")

    async with authed_client(env["viewer"]) as client:
        entries = (await client.get(f"/api/v1/tasks/{task['id']}/activity")).json()["items"]
        assert [e["verb"] for e in entries] == [
            "task.created",
            "task.field_changed",
            "task.moved",
            "task.deleted",
            "task.restored",
        ]
        assert [e["id"] for e in entries] == sorted(e["id"] for e in entries)
        assert entries[0]["actor"]["username"] == env["owner"].username
        assert entries[1]["actor"]["username"] == env["member"].username
        assert entries[2]["changes"] == {
            "from_status_id": env["todo"].id,
            "to_status_id": env["doing"].id,
        }

        # Project cursor walks every entry exactly once, ascending.
        page1 = (await client.get(f"/api/v1/projects/{project.id}/activity?limit=2")).json()[
            "items"
        ]
        assert len(page1) == 2
        page2 = (
            await client.get(
                f"/api/v1/projects/{project.id}/activity?after_id={page1[-1]['id']}&limit=2"
            )
        ).json()["items"]
        rest = (
            await client.get(
                f"/api/v1/projects/{project.id}/activity?after_id={page1[-1]['id']}&limit=500"
            )
        ).json()["items"]
        assert [e["id"] for e in page2] == [e["id"] for e in rest[:2]]
        all_ids = [e["id"] for e in page1] + [e["id"] for e in rest]
        assert all_ids == sorted(all_ids) and len(all_ids) == len(set(all_ids))
        assert all(e["project_id"] == project.id for e in rest)
        other_entries = (await client.get(f"/api/v1/tasks/{other['id']}/activity")).json()["items"]
        assert all(e["id"] in all_ids for e in other_entries)

    async with authed_client(env["outsider"]) as client:
        assert (await client.get(f"/api/v1/tasks/{task['id']}/activity")).status_code == 404
        assert (await client.get(f"/api/v1/projects/{project.id}/activity")).status_code == 404


async def test_record_activity_writer_system_actor(db_session) -> None:
    env = await _project_with_roles(db_session, name="Writer", prefix="WRI")
    row = await record_activity(
        db_session,
        workspace_id=env["workspace"].id,
        project_id=env["project"].id,
        task_id=None,
        actor_id=None,
        verb="task.created",
        changes={"system": True},
    )
    await db_session.commit()
    stored = await db_session.get(ActivityEvent, row.id)
    assert stored is not None
    assert stored.actor_id is None and stored.verb == "task.created"


async def test_publish_after_commit_survives_raising_subscriber(
    authed_client, db_session, app
) -> None:
    env = await _project_with_roles(db_session, name="Publish", prefix="PUB")
    seen = []

    def broken(event) -> None:
        raise RuntimeError("subscriber exploded")

    def recording(event) -> None:
        seen.append(event)

    bus = app.state.event_bus
    assert isinstance(bus, InProcessEventBus)
    bus.subscribe(broken)
    bus.subscribe(recording)
    async with authed_client(env["owner"]) as client:
        created = await _create_ok(client, env, "Published")
    assert len(seen) == 1
    event = seen[0]
    assert event.verb == "task.created"
    assert event.task_id == created["id"]
    assert event.project_id == env["project"].id
    assert isinstance(event.activity_id, int) and event.activity_id > 0


async def _wait_for_lock_wait(session_factory) -> None:
    while True:
        async with session_factory() as probe:
            waiting = await probe.scalar(text("SELECT count(*) FROM pg_locks WHERE NOT granted"))
        if waiting:
            return
        await asyncio.sleep(0)


async def test_concurrent_move_row_lock_serializes_loser(
    authed_client, db_session, session_factory
) -> None:
    """Session A holds the task row lock mid-move; the endpoint's move blocks
    on it, then loses the version check once A commits (409, no sleeps)."""
    env = await _project_with_roles(db_session, name="Concurrent", prefix="CON")
    async with authed_client(env["owner"]) as client:
        first = await _create_ok(client, env, "A")
        second = await _create_ok(client, env, "B")
        third = await _create_ok(client, env, "C")

    async with session_factory() as session_a:
        locked = await session_a.scalar(
            select(Task).where(Task.id == first["id"]).with_for_update()
        )
        assert locked is not None
        locked.position_key = key_between(third["position_key"], None)
        locked.version += 1
        await session_a.flush()  # lock held, change uncommitted

        async with authed_client(env["owner"]) as client:
            pending = asyncio.create_task(
                client.post(
                    f"/api/v1/tasks/{first['id']}/move",
                    json={"status_id": env["todo"].id, "version": 1},
                )
            )
            await asyncio.wait_for(_wait_for_lock_wait(session_factory), timeout=15)
            await session_a.commit()
            response = await asyncio.wait_for(pending, timeout=15)
        assert response.status_code == 409, response.text
        assert response.json()["code"] == "version_conflict"

    async with authed_client(env["owner"]) as client:
        listed = (await _top_level(client, env["project"])).json()["items"]
        assert [item["title"] for item in listed] == ["B", "C", "A"]
        keys = [item["position_key"] for item in listed]
        assert len(keys) == len(set(keys))
        moved = next(item for item in listed if item["id"] == first["id"])
        assert moved["version"] == 2
        assert second["id"] != third["id"]


async def test_concurrent_different_task_moves_serialise_on_column_lock(
    authed_client, db_session, session_factory
) -> None:
    """Fix round 1 (Important 1): two moves of DIFFERENT tasks appending to
    the same column serialise on the per-(project,status) advisory lock.

    Session A performs a move of task B under the column lock and holds it
    uncommitted; the endpoint move of task C blocks on the advisory lock
    (detected via pg_locks, no timed sleeps). After A commits, C's move
    re-reads the pool fresh, appends after B, and succeeds — distinct keys,
    sane order, both moves applied serially.
    """
    env = await _project_with_roles(db_session, name="ConcurrentDiff", prefix="CD")
    project, todo = env["project"], env["todo"]
    async with authed_client(env["owner"]) as client:
        first = await _create_ok(client, env, "A")
        second = await _create_ok(client, env, "B")
        third = await _create_ok(client, env, "C")
        fourth = await _create_ok(client, env, "D")

    async with session_factory() as session_a:
        # First move, mirroring the endpoint: column advisory lock, then the
        # row update — held uncommitted while the second move queues.
        await session_a.execute(
            text("SELECT pg_advisory_xact_lock(:project_id, :status_id)"),
            {"project_id": project.id, "status_id": todo.id},
        )
        locked_second = await session_a.scalar(
            select(Task).where(Task.id == second["id"]).with_for_update()
        )
        assert locked_second is not None
        locked_second.position_key = key_between(fourth["position_key"], None)
        locked_second.version += 1
        await session_a.flush()

        async with authed_client(env["owner"]) as client:
            pending = asyncio.create_task(
                client.post(
                    f"/api/v1/tasks/{third['id']}/move",
                    json={"status_id": todo.id, "version": 1},
                )
            )
            await asyncio.wait_for(_wait_for_lock_wait(session_factory), timeout=15)
            await session_a.commit()
            response = await asyncio.wait_for(pending, timeout=15)
        assert response.status_code == 200, response.text
        assert response.json()["version"] == 2
        assert response.json()["status_id"] == todo.id

    async with authed_client(env["owner"]) as client:
        listed = (await _top_level(client, project)).json()["items"]
        assert [item["title"] for item in listed] == ["A", "D", "B", "C"]
        keys = [item["position_key"] for item in listed]
        assert len(keys) == len(set(keys)) == 4
        by_title = {item["title"]: item for item in listed}
        assert by_title["B"]["position_key"] < by_title["C"]["position_key"]
        assert by_title["B"]["version"] == 2
        assert by_title["A"]["version"] == 1 and by_title["D"]["version"] == 1
        assert first["id"] != fourth["id"]


async def test_viewer_read_only_and_outsider_invisible_matrix(authed_client, db_session) -> None:
    env = await _project_with_roles(db_session, name="Matrix", prefix="MAT")
    async with authed_client(env["owner"]) as client:
        task = await _create_ok(client, env, "Matrix task")
    project_id = env["project"].id
    board_id = env["board"].id
    task_id = task["id"]

    async with authed_client(env["viewer"]) as client:
        assert (await client.get(f"/api/v1/projects/{project_id}/tasks")).status_code == 200
        assert (await client.get(f"/api/v1/tasks/{task_id}")).status_code == 200
        assert (
            await client.get(f"/api/v1/projects/{project_id}/boards/{board_id}/columns")
        ).status_code == 200
        assert (await client.get(f"/api/v1/tasks/{task_id}/activity")).status_code == 200
        assert (await client.get(f"/api/v1/projects/{project_id}/activity")).status_code == 200
        assert (
            await client.get(f"/api/v1/workspaces/{env['workspace'].id}/tags")
        ).status_code == 200
        assert (
            await client.post(f"/api/v1/projects/{project_id}/tasks", json={"title": "X"})
        ).status_code == 403
        assert (
            await client.patch(
                f"/api/v1/tasks/{task_id}", json={"title": "X", "version": task["version"]}
            )
        ).status_code == 403
        assert (
            await client.post(
                f"/api/v1/tasks/{task_id}/move",
                json={"status_id": env["todo"].id, "version": task["version"]},
            )
        ).status_code == 403
        assert (await client.delete(f"/api/v1/tasks/{task_id}")).status_code == 403
        assert (await client.post(f"/api/v1/tasks/{task_id}/duplicate")).status_code == 403

    async with authed_client(env["outsider"]) as client:
        assert (await client.get(f"/api/v1/projects/{project_id}/tasks")).status_code == 404
        assert (await client.get(f"/api/v1/tasks/{task_id}")).status_code == 404
        assert (
            await client.get(f"/api/v1/projects/{project_id}/boards/{board_id}/columns")
        ).status_code == 404
        assert (await client.get(f"/api/v1/tasks/{task_id}/activity")).status_code == 404
        assert (
            await client.patch(
                f"/api/v1/tasks/{task_id}", json={"title": "X", "version": task["version"]}
            )
        ).status_code == 404
        assert (await client.delete(f"/api/v1/tasks/{task_id}")).status_code == 404


async def test_rapid_creates_keys_unique_and_sequential(authed_client, db_session) -> None:
    env = await _project_with_roles(db_session, name="Rapid", prefix="RAP")
    async with authed_client(env["owner"]) as client:
        numbers = []
        for index in range(10):
            body = await _create_ok(client, env, f"Rapid {index}")
            numbers.append(body["task_number"])
        assert numbers == list(range(1, 11))
        positions = [
            item["position_key"]
            for item in (await _top_level(client, env["project"])).json()["items"]
        ]
        assert len(positions) == len(set(positions)) == 10


async def test_tag_watcher_relation_mutations_record_and_publish_activity(
    authed_client, db_session, app
) -> None:
    """I5: silent mutations now record activity in-transaction and publish
    the committed row on the bus (id-only changes, no duplicate on no-op)."""
    env = await _project_with_roles(db_session, name="SilentMut", prefix="SIL")
    published = []

    async def collect(event) -> None:
        published.append(event)

    bus = app.state.event_bus
    bus.subscribe(collect)
    try:
        async with authed_client(env["owner"]) as client:
            task = await _create_ok(client, env, "Mutation target")
            other = await _create_ok(client, env, "Mutation other")
            tag = await client.post(
                f"/api/v1/workspaces/{env['workspace'].id}/tags", json={"name": "bug"}
            )
            assert tag.status_code == 201, tag.text
            tag_id = tag.json()["id"]
            published.clear()

            assert (
                await client.put(f"/api/v1/tasks/{task['id']}/tags/{tag_id}")
            ).status_code == 204
            # Idempotent re-attach is a no-op: no second activity row.
            assert (
                await client.put(f"/api/v1/tasks/{task['id']}/tags/{tag_id}")
            ).status_code == 204
            assert (
                await client.delete(f"/api/v1/tasks/{task['id']}/tags/{tag_id}")
            ).status_code == 204
            assert (
                await client.put(f"/api/v1/tasks/{task['id']}/watchers/{env['member'].id}")
            ).status_code == 204
            assert (
                await client.delete(f"/api/v1/tasks/{task['id']}/watchers/{env['member'].id}")
            ).status_code == 204
            relation = await client.post(
                f"/api/v1/tasks/{task['id']}/relations",
                json={"related_task_id": other["id"], "relation": "blocks"},
            )
            assert relation.status_code == 201, relation.text
            assert (
                await client.delete(f"/api/v1/tasks/{task['id']}/relations/{relation.json()['id']}")
            ).status_code == 204

            activity = (await client.get(f"/api/v1/tasks/{task['id']}/activity")).json()["items"]
    finally:
        bus.unsubscribe(collect)

    expected_verbs = [
        "task.tag_added",
        "task.tag_removed",
        "task.watcher_added",
        "task.watcher_removed",
        "task.relation_added",
        "task.relation_removed",
    ]
    recorded = [
        (item["verb"], item["changes"]) for item in activity if item["verb"] in expected_verbs
    ]
    assert recorded == [
        ("task.tag_added", {"tag_id": tag_id}),
        ("task.tag_removed", {"tag_id": tag_id}),
        ("task.watcher_added", {"user_id": env["member"].id}),
        ("task.watcher_removed", {"user_id": env["member"].id}),
        ("task.relation_added", {"related_task_id": other["id"], "relation": "blocks"}),
        ("task.relation_removed", {"related_task_id": other["id"], "relation": "blocks"}),
    ]
    # Removing the blocks relation unblocks `other`: one extra activity row
    # (on the blocked task) is recorded and published after the relation row.
    assert [event.verb for event in published] == [*expected_verbs, "task.unblocked"]
    assert all(event.task_id == task["id"] for event in published[:-1])
    assert published[-1].task_id == other["id"]
    assert all(event.project_id == env["project"].id for event in published)
    assert all(isinstance(event.activity_id, int) and event.activity_id > 0 for event in published)


async def test_list_advanced_filters_creator_watcher_and_completion(
    authed_client, db_session
) -> None:
    env = await _project_with_roles(db_session, name="Advanced", prefix="ADV")
    project = env["project"]
    today = _today()
    async with authed_client(env["owner"]) as client:
        high = await _create_ok(
            client,
            env,
            "High due",
            priority="high",
            due_date=(today + timedelta(days=2)).isoformat(),
            start_date=today.isoformat(),
        )
        urgent = await _create_ok(
            client, env, "Urgent", priority="urgent", due_date=today.isoformat()
        )
        low = await _create_ok(client, env, "Low", priority="low")
        done = await _create_ok(client, env, "Done", status_id=env["done"].id)
        watched = await _create_ok(client, env, "Watched")
        watch = await client.put(f"/api/v1/tasks/{watched['id']}/watchers/{env['owner'].id}")
        assert watch.status_code == 204
    async with authed_client(env["member"]) as client:
        by_member = await _create_ok(client, env, "By member")

    base = f"/api/v1/projects/{project.id}/tasks"

    def ids_of(body) -> list[int]:
        return [item["id"] for item in body.json()["items"]]

    async with authed_client(env["owner"]) as client:
        # Repeatable priority is any-of and keeps the default order.
        assert ids_of(await client.get(f"{base}?priority=high&priority=urgent")) == [
            high["id"],
            urgent["id"],
        ]
        # Inclusive date bounds; unset dates are excluded by a bound.
        assert ids_of(await client.get(f"{base}?due_before={today.isoformat()}")) == [urgent["id"]]
        assert ids_of(await client.get(f"{base}?due_after={today.isoformat()}")) == [
            high["id"],
            urgent["id"],
        ]
        assert ids_of(await client.get(f"{base}?start_after={today.isoformat()}")) == [high["id"]]
        assert ids_of(await client.get(f"{base}?start_before={today.isoformat()}")) == [high["id"]]
        assert ids_of(await client.get(f"{base}?created_by=me")) == [
            high["id"],
            urgent["id"],
            low["id"],
            watched["id"],
            done["id"],
        ]
        assert ids_of(await client.get(f"{base}?created_by={env['member'].id}")) == [
            by_member["id"]
        ]
        assert ids_of(await client.get(f"{base}?watcher=me")) == [watched["id"]]
        assert ids_of(await client.get(f"{base}?completed=true")) == [done["id"]]
        completed_false = ids_of(await client.get(f"{base}?completed=false"))
        assert done["id"] not in completed_false
        assert len(completed_false) == 5

        assert (await client.get(f"{base}?priority=loud")).status_code == 422
        assert (await client.get(f"{base}?created_by=abc")).status_code == 422
        assert (await client.get(f"{base}?watcher=abc")).status_code == 422


async def test_list_sort_is_server_side_and_stable(authed_client, db_session) -> None:
    env = await _project_with_roles(db_session, name="Sorting", prefix="SRT")
    project = env["project"]
    base = f"/api/v1/projects/{project.id}/tasks"
    async with authed_client(env["owner"]) as client:
        first = await _create_ok(client, env, "Bravo", priority="high", due_date="2026-03-02")
        second = await _create_ok(client, env, "Alpha", priority="urgent", due_date="2026-03-01")
        third = await _create_ok(client, env, "Charlie", priority="high")

        def titles(body) -> list[str]:
            return [item["title"] for item in body.json()["items"]]

        # Severity order, not the alphabetical enum text; ties break on id
        # in the requested direction (Charlie id 3 before Bravo id 1 on desc).
        assert titles(await client.get(f"{base}?sort=priority:desc")) == [
            "Alpha",
            "Charlie",
            "Bravo",
        ]
        assert titles(await client.get(f"{base}?sort=priority:asc")) == [
            "Bravo",
            "Charlie",
            "Alpha",
        ]
        # Nulls sort last in both directions.
        assert titles(await client.get(f"{base}?sort=due_date:asc")) == [
            "Alpha",
            "Bravo",
            "Charlie",
        ]
        assert titles(await client.get(f"{base}?sort=due_date:desc")) == [
            "Bravo",
            "Alpha",
            "Charlie",
        ]
        assert titles(await client.get(f"{base}?sort=title:asc")) == [
            "Alpha",
            "Bravo",
            "Charlie",
        ]
        assert titles(await client.get(f"{base}?sort=key:desc")) == [
            "Charlie",
            "Alpha",
            "Bravo",
        ]
        assert (await client.get(f"{base}?sort=bogus:asc")).status_code == 422
        assert (await client.get(f"{base}?sort=priority:sideways")).status_code == 422

        full = titles(await client.get(f"{base}?sort=priority:desc"))
        page1 = titles(await client.get(f"{base}?sort=priority:desc&limit=2&offset=0"))
        page2 = titles(await client.get(f"{base}?sort=priority:desc&limit=2&offset=2"))
        assert page1 + page2 == full
        assert first["id"] != second["id"] != third["id"]


async def test_task_list_query_count_is_page_size_independent(authed_client, db_session) -> None:
    """The list read model batches its lookups: no per-task N+1 queries."""
    env = await _project_with_roles(db_session, name="Queries", prefix="QRY")
    project = env["project"]
    bind = db_session.get_bind()
    sync_engine = getattr(bind, "sync_engine", bind)

    async def measured(client, limit: int) -> int:
        statements: list[str] = []

        def before_cursor_execute(conn, cursor, statement, parameters, context, executemany):
            statements.append(statement)

        event.listen(sync_engine, "before_cursor_execute", before_cursor_execute)
        try:
            response = await client.get(f"/api/v1/projects/{project.id}/tasks?limit={limit}")
        finally:
            event.remove(sync_engine, "before_cursor_execute", before_cursor_execute)
        assert response.status_code == 200, response.text
        assert len(response.json()["items"]) == min(limit, 12)
        return sum(1 for statement in statements if statement.lstrip().upper().startswith("SELECT"))

    async with authed_client(env["owner"]) as client:
        for index in range(12):
            await _create_ok(client, env, f"Task {index}", assignee_id=env["assignee"].id)
        await measured(client, 1)  # warm any per-app caches before comparing
        small = await measured(client, 1)
        large = await measured(client, 12)
        assert small == large
        assert small <= 25
