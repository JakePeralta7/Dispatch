"""Template APIs: project snapshots, instantiation, date math, task templates."""

from __future__ import annotations

from datetime import date

from app.services.templates import shift_date
from tests.api_helpers import (
    add_project_member,
    add_workspace_member,
    create_board,
    create_seeded_project,
    create_status,
    create_user,
    create_workspace,
)

# --- pure date math ---------------------------------------------------------


def test_shift_date_calendar_and_weekends() -> None:
    assert shift_date(date(2026, 3, 2), 5) == date(2026, 3, 7)
    assert shift_date(date(2026, 3, 2), 0) == date(2026, 3, 2)
    assert shift_date(date(2026, 3, 9), -7) == date(2026, 3, 2)
    # 2026-03-06 is a Friday: one business day later is Monday.
    assert shift_date(date(2026, 3, 6), 1, skip_weekends=True) == date(2026, 3, 9)
    # A weekend base is not counted itself.
    assert shift_date(date(2026, 3, 7), 1, skip_weekends=True) == date(2026, 3, 9)
    assert shift_date(date(2026, 3, 9), -1, skip_weekends=True) == date(2026, 3, 6)


def test_shift_date_leap_and_dst_boundaries() -> None:
    assert shift_date(date(2024, 2, 28), 2) == date(2024, 3, 1)
    assert shift_date(date(2023, 2, 28), 2) == date(2023, 3, 2)
    # US DST starts 2026-03-08; dates carry no clock, so a weekend-skipping
    # shift across it is exactly the Monday.
    assert shift_date(date(2026, 3, 6), 1, skip_weekends=True) == date(2026, 3, 9)
    # Twelve business days from a leap day crosses the month boundary.
    assert shift_date(date(2024, 2, 29), 12, skip_weekends=True) == date(2024, 3, 18)


# --- project templates end to end -------------------------------------------


async def _env(db_session):
    owner = await create_user(db_session, "tpl-owner")
    member = await create_user(db_session, "tpl-member")
    viewer = await create_user(db_session, "tpl-viewer")
    outsider = await create_user(db_session, "tpl-outsider")
    workspace = await create_workspace(db_session, name="Templates")
    for user, role in ((owner, "admin"), (member, "member"), (viewer, "viewer")):
        await add_workspace_member(db_session, workspace, user, role)
    project, board, todo, doing, done = await create_seeded_project(
        db_session, workspace, name="Source", key_prefix="SRC"
    )
    for user, role in ((owner, "admin"), (member, "member"), (viewer, "viewer")):
        await add_project_member(db_session, project, user, role)
    return {
        "owner": owner,
        "member": member,
        "viewer": viewer,
        "outsider": outsider,
        "workspace": workspace,
        "project": project,
        "board": board,
        "todo": todo,
        "doing": doing,
        "done": done,
    }


async def _create_task(client, project_id: int, **body) -> dict:
    body.setdefault("title", "Task")
    response = await client.post(f"/api/v1/projects/{project_id}/tasks", json=body)
    assert response.status_code == 201, response.text
    return response.json()


async def _seed_source(client, env) -> dict:
    """A source project with a field, two dated tasks, a subtask, tag and relation."""
    workspace_id = env["workspace"].id
    project_id = env["project"].id
    field_response = await client.post(
        f"/api/v1/workspaces/{workspace_id}/custom-fields",
        json={
            "name": "Severity",
            "field_type": "single_select",
            "options": [
                {"id": "low", "label": "Low"},
                {"id": "high", "label": "High"},
            ],
        },
    )
    assert field_response.status_code == 201, field_response.text
    field = field_response.json()
    enabled = await client.post(
        f"/api/v1/projects/{project_id}/custom-fields",
        json={"field_id": field["id"], "is_required": False},
    )
    assert enabled.status_code == 201, enabled.text
    tag_response = await client.post(
        f"/api/v1/workspaces/{workspace_id}/tags", json={"name": "bug", "color": "#f00"}
    )
    assert tag_response.status_code == 201, tag_response.text
    tag = tag_response.json()
    first = await _create_task(
        client,
        project_id,
        title="First",
        start_date="2026-03-02",
        due_date="2026-03-06",
        assignee_id=env["member"].id,
        custom_field_values=[{"field_id": field["id"], "value": "high"}],
    )
    second = await _create_task(
        client,
        project_id,
        title="Second",
        start_date="2026-03-09",
        due_date="2026-03-13",
    )
    subtask = await _create_task(
        client,
        project_id,
        title="Sub",
        parent_task_id=first["id"],
        start_date="2026-03-04",
        due_date="2026-03-04",
    )
    attach = await client.put(f"/api/v1/tasks/{first['id']}/tags/{tag['id']}")
    assert attach.status_code == 204, attach.text
    relation = await client.post(
        f"/api/v1/tasks/{first['id']}/relations",
        json={"related_task_id": second["id"], "relation": "blocks"},
    )
    assert relation.status_code == 201, relation.text
    return {"field": field, "tag": tag, "first": first, "second": second, "subtask": subtask}


async def test_project_template_round_trip(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        seeded = await _seed_source(client, env)
        saved = await client.post(
            f"/api/v1/workspaces/{env['workspace'].id}/project-templates",
            json={"project_id": env["project"].id, "name": "Delivery"},
        )
        assert saved.status_code == 201, saved.text
        template = saved.json()
        assert template["task_count"] == 2
        assert template["subtask_count"] == 1
        assert template["field_count"] == 1
        assert template["relation_count"] == 1

        detail = await client.get(
            f"/api/v1/workspaces/{env['workspace'].id}/project-templates/{template['id']}"
        )
        assert detail.status_code == 200, detail.text
        snapshot = detail.json()["snapshot"]
        assert snapshot["format_version"] == "1.0.0"
        first_snapshot = next(t for t in snapshot["tasks"] if t["title"] == "First")
        assert first_snapshot["start_offset"] == 0
        assert first_snapshot["due_offset"] == 4
        assert first_snapshot["custom_fields"] == {"Severity": "high"}

        instantiated = await client.post(
            f"/api/v1/workspaces/{env['workspace'].id}/project-templates/"
            f"{template['id']}/instantiate",
            json={
                "name": "Delivery Copy",
                "start_date": "2026-04-01",
                "owner_id": env["owner"].id,
                "assignee_policy": "owner",
            },
        )
        assert instantiated.status_code == 201, instantiated.text
        result = instantiated.json()
        new_project_id = result["project"]["id"]
        assert result["project"]["name"] == "Delivery Copy"
        assert result["project"]["key_prefix"] != env["project"].key_prefix
        assert result["counts"]["tasks"] == 2
        assert result["counts"]["subtasks"] == 1
        assert result["counts"]["relations"] == 1
        assert result["counts"]["assignees"] == 1

        statuses = await client.get(f"/api/v1/projects/{new_project_id}/statuses")
        assert {row["name"] for row in statuses.json()["items"]} == {
            "Todo",
            "In Progress",
            "Done",
        }
        boards = await client.get(f"/api/v1/projects/{new_project_id}/boards")
        assert len(boards.json()["items"]) == 1
        fields = await client.get(f"/api/v1/projects/{new_project_id}/custom-fields")
        assert [row["field"]["name"] for row in fields.json()["items"]] == ["Severity"]

        tasks = (await client.get(f"/api/v1/projects/{new_project_id}/tasks")).json()["items"]
        by_title = {task["title"]: task for task in tasks}
        assert by_title["First"]["start_date"] == "2026-04-01"
        assert by_title["First"]["due_date"] == "2026-04-05"
        assert by_title["First"]["assignee_id"] == env["owner"].id
        assert by_title["Second"]["start_date"] == "2026-04-08"
        assert by_title["Second"]["due_date"] == "2026-04-12"
        assert by_title["Sub"]["start_date"] == "2026-04-03"
        assert by_title["Sub"]["parent_task_id"] == by_title["First"]["id"]

        first_detail = await client.get(f"/api/v1/tasks/{by_title['First']['id']}")
        assert first_detail.status_code == 200, first_detail.text
        detail_body = first_detail.json()
        assert [tag["name"] for tag in detail_body["tags"]] == ["bug"]
        relation_directions = {
            row["direction"]: row["other_title"] for row in detail_body["relations"]
        }
        assert relation_directions == {"blocks": "Second"}
        values = {
            item["field_id"]: item["value"] for item in by_title["First"]["custom_field_values"]
        }
        assert values == {seeded["field"]["id"]: "high"}

        # A second instantiation gets a unique slug and key prefix.
        again = await client.post(
            f"/api/v1/workspaces/{env['workspace'].id}/project-templates/"
            f"{template['id']}/instantiate",
            json={"name": "Delivery Copy", "start_date": "2026-04-01"},
        )
        assert again.status_code == 201, again.text
        assert again.json()["project"]["id"] != new_project_id
        assert again.json()["project"]["slug"] != result["project"]["slug"]
        assert again.json()["project"]["key_prefix"] != result["project"]["key_prefix"]
        # Default policy drops assignees, so the copied "First" is unassigned.
        repeated_tasks = (
            await client.get(f"/api/v1/projects/{again.json()['project']['id']}/tasks")
        ).json()["items"]
        repeated_first = next(task for task in repeated_tasks if task["title"] == "First")
        assert repeated_first["assignee_id"] is None

        caller_assigned = await client.post(
            f"/api/v1/workspaces/{env['workspace'].id}/project-templates/"
            f"{template['id']}/instantiate",
            json={"name": "Caller Assigned", "assignee_policy": "caller"},
        )
        assert caller_assigned.status_code == 201, caller_assigned.text
        caller_tasks = (
            await client.get(f"/api/v1/projects/{caller_assigned.json()['project']['id']}/tasks")
        ).json()["items"]
        caller_first = next(task for task in caller_tasks if task["title"] == "First")
        assert caller_first["assignee_id"] == env["owner"].id


async def test_project_template_keeps_co_assignees(authed_client, db_session) -> None:
    env = await _env(db_session)
    library = f"/api/v1/workspaces/{env['workspace'].id}/project-templates"
    async with authed_client(env["owner"]) as client:
        await _create_task(
            client,
            env["project"].id,
            title="Pair",
            assignee_id=env["member"].id,
            assignees=[env["member"].id, env["owner"].id],
        )
        template = (
            await client.post(library, json={"project_id": env["project"].id, "name": "Pairs"})
        ).json()
        detail = (await client.get(f"{library}/{template['id']}")).json()["snapshot"]
        first = detail["tasks"][0]
        assert first["assignee"]["user_id"] == env["member"].id
        assert [entry["user_id"] for entry in first["co_assignees"]] == [env["owner"].id]

        instantiated = await client.post(
            f"{library}/{template['id']}/instantiate",
            json={
                "name": "Pairs Copy",
                "owner_id": env["member"].id,
                "assignee_policy": "preserve",
            },
        )
        assert instantiated.status_code == 201, instantiated.text
        result = instantiated.json()
        assert result["counts"]["assignees"] == 2
        tasks = (await client.get(f"/api/v1/projects/{result['project']['id']}/tasks")).json()[
            "items"
        ]
        copied = next(task for task in tasks if task["title"] == "Pair")
        assert copied["assignee_id"] == env["member"].id
        assert {entry["user"]["id"] for entry in copied["assignees"]} == {
            env["member"].id,
            env["owner"].id,
        }


async def test_project_template_skip_weekends(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        await _seed_source(client, env)
        template = (
            await client.post(
                f"/api/v1/workspaces/{env['workspace'].id}/project-templates",
                json={"project_id": env["project"].id, "name": "Weekends"},
            )
        ).json()
        response = await client.post(
            f"/api/v1/workspaces/{env['workspace'].id}/project-templates/"
            f"{template['id']}/instantiate",
            json={
                "name": "Business Days",
                # Friday 2026-04-03.
                "start_date": "2026-04-03",
                "skip_weekends": True,
            },
        )
        assert response.status_code == 201, response.text
        project_id = response.json()["project"]["id"]
        tasks = (await client.get(f"/api/v1/projects/{project_id}/tasks")).json()["items"]
        by_title = {task["title"]: task for task in tasks}
        # Offset 4 calendar days from Friday, counting only Mon-Fri: Thursday.
        assert by_title["First"]["due_date"] == "2026-04-09"
        # Offset 11: Monday 2026-04-20.
        assert by_title["Second"]["due_date"] == "2026-04-20"


async def test_project_template_idempotency(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        await _seed_source(client, env)
        template = (
            await client.post(
                f"/api/v1/workspaces/{env['workspace'].id}/project-templates",
                json={"project_id": env["project"].id, "name": "Idempotent"},
            )
        ).json()
        path = (
            f"/api/v1/workspaces/{env['workspace'].id}/project-templates/"
            f"{template['id']}/instantiate"
        )
        body = {"name": "Once", "start_date": "2026-05-01"}
        first = await client.post(path, json=body, headers={"Idempotency-Key": "key-1"})
        assert first.status_code == 201, first.text
        second = await client.post(path, json=body, headers={"Idempotency-Key": "key-1"})
        assert second.status_code == 201, second.text
        assert second.headers.get("Idempotency-Replayed") == "true"
        assert second.json()["project"]["id"] == first.json()["project"]["id"]
        assert second.json()["replayed"] is True
        reused = await client.post(
            path,
            json={"name": "Different", "start_date": "2026-05-01"},
            headers={"Idempotency-Key": "key-1"},
        )
        assert reused.status_code == 422, reused.text
        assert reused.json()["code"] == "idempotency_key_reused"

        projects = (await client.get(f"/api/v1/workspaces/{env['workspace'].id}/projects")).json()
        named = [row for row in projects["items"] if row["name"] == "Once"]
        assert len(named) == 1


async def test_template_permissions_and_duplicates(authed_client, db_session) -> None:
    env = await _env(db_session)
    library = f"/api/v1/workspaces/{env['workspace'].id}/project-templates"
    async with authed_client(env["owner"]) as client:
        await _seed_source(client, env)
        saved = await client.post(library, json={"project_id": env["project"].id, "name": "Shared"})
        assert saved.status_code == 201, saved.text
        template_id = saved.json()["id"]
        duplicate = await client.post(
            library, json={"project_id": env["project"].id, "name": "Shared"}
        )
        assert duplicate.status_code == 409, duplicate.text
        assert duplicate.json()["code"] == "template_name_taken"

    async with authed_client(env["outsider"]) as client:
        assert (await client.get(library)).status_code == 404
        instantiate = await client.post(
            f"{library}/{template_id}/instantiate", json={"name": "Nope"}
        )
        assert instantiate.status_code == 404

    async with authed_client(env["viewer"]) as client:
        create = await client.post(
            library, json={"project_id": env["project"].id, "name": "Viewer"}
        )
        assert create.status_code == 403, create.text
        instantiate = await client.post(
            f"{library}/{template_id}/instantiate", json={"name": "Nope"}
        )
        assert instantiate.status_code == 403, instantiate.text


# --- task templates ---------------------------------------------------------


async def test_task_template_round_trip(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        field = (
            await client.post(
                f"/api/v1/workspaces/{env['workspace'].id}/custom-fields",
                json={
                    "name": "Environment",
                    "field_type": "single_select",
                    "options": [
                        {"id": "prod", "label": "Production"},
                        {"id": "stage", "label": "Staging"},
                    ],
                },
            )
        ).json()
        enabled = await client.post(
            f"/api/v1/projects/{env['project'].id}/custom-fields",
            json={"field_id": field["id"]},
        )
        assert enabled.status_code == 201, enabled.text
        created = await client.post(
            f"/api/v1/workspaces/{env['workspace'].id}/task-templates",
            json={
                "name": "Incident",
                "title": "Investigate incident",
                "priority": "high",
                "estimate": 3,
                "status_name": "In Progress",
                "custom_fields": {"Environment": "Production"},
                "tag_names": ["incident", "bug"],
                "subtasks": [
                    {"title": "Reproduce", "priority": "medium"},
                    {"title": "Write postmortem"},
                ],
            },
        )
        assert created.status_code == 201, created.text
        template = created.json()
        assert template["priority"] == "high"
        assert len(template["subtasks"]) == 2

        listed = await client.get(f"/api/v1/workspaces/{env['workspace'].id}/task-templates")
        assert [row["name"] for row in listed.json()["items"]] == ["Incident"]

        instantiated = await client.post(
            f"/api/v1/projects/{env['project'].id}/task-templates/{template['id']}/instantiate",
            json={"title": "Incident 42", "assignee_id": env["member"].id},
        )
        assert instantiated.status_code == 201, instantiated.text
        result = instantiated.json()
        task = result["task"]
        assert task["title"] == "Incident 42"
        assert task["priority"] == "high"
        assert task["estimate"] == 3
        assert task["assignee_id"] == env["member"].id
        assert task["status"]["name"] == "In Progress"
        assert len(result["subtask_ids"]) == 2
        detail = await client.get(f"/api/v1/tasks/{task['id']}")
        body = detail.json()
        assert len(body["subtasks"]) == 2
        assert [tag["name"] for tag in body["tags"]] == ["bug", "incident"]
        assert {item["field_id"]: item["value"] for item in task["custom_field_values"]} == {
            field["id"]: "prod"
        }

        patched = await client.patch(
            f"/api/v1/workspaces/{env['workspace'].id}/task-templates/{template['id']}",
            json={"name": "Incident v2", "tag_names": []},
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["name"] == "Incident v2"
        assert patched.json()["tag_names"] == []

        deleted = await client.delete(
            f"/api/v1/workspaces/{env['workspace'].id}/task-templates/{template['id']}"
        )
        assert deleted.status_code == 204


async def test_project_template_inherits_project_visibility(authed_client, db_session) -> None:
    env = await _env(db_session)
    lurker = await create_user(db_session, "tpl-lurker")  # workspace viewer, no project
    ws_member = await create_user(db_session, "tpl-ws-member")  # workspace member, no project
    await add_workspace_member(db_session, env["workspace"], lurker, "viewer")
    await add_workspace_member(db_session, env["workspace"], ws_member, "member")
    library = f"/api/v1/workspaces/{env['workspace'].id}/project-templates"
    async with authed_client(env["owner"]) as client:
        await _seed_source(client, env)
        saved = await client.post(
            library, json={"project_id": env["project"].id, "name": "Private snapshot"}
        )
        assert saved.status_code == 201, saved.text
        template_id = saved.json()["id"]
        assert saved.json()["source_project_id"] == env["project"].id

    for user in (lurker, ws_member):
        async with authed_client(user) as client:
            listed = await client.get(library)
            assert listed.status_code == 200, listed.text
            assert listed.json()["items"] == []
            detail = await client.get(f"{library}/{template_id}")
            assert detail.status_code == 404, detail.text
            assert "First" not in detail.text
            assert "Severity" not in detail.text
            instantiate = await client.post(
                f"{library}/{template_id}/instantiate", json={"name": "Leak"}
            )
            assert instantiate.status_code == 404, instantiate.text
            assert "First" not in instantiate.text

    # A project viewer can read the snapshot but cannot instantiate a copy.
    async with authed_client(env["viewer"]) as client:
        detail = await client.get(f"{library}/{template_id}")
        assert detail.status_code == 200, detail.text
        instantiate = await client.post(
            f"{library}/{template_id}/instantiate", json={"name": "Nope"}
        )
        assert instantiate.status_code == 403, instantiate.text


async def test_duplicate_status_and_board_names_keep_their_rows(authed_client, db_session) -> None:
    env = await _env(db_session)
    second_status = await create_status(db_session, env["project"], name="Todo", category="todo")
    second_board = await create_board(db_session, env["project"], name="Board")
    async with authed_client(env["owner"]) as client:
        await _create_task(
            client,
            env["project"].id,
            title="In first",
            status_id=env["todo"].id,
            board_id=env["board"].id,
        )
        await _create_task(
            client,
            env["project"].id,
            title="In second",
            status_id=second_status.id,
            board_id=second_board.id,
        )
        template = (
            await client.post(
                f"/api/v1/workspaces/{env['workspace'].id}/project-templates",
                json={"project_id": env["project"].id, "name": "Duplicates"},
            )
        ).json()
        response = await client.post(
            f"/api/v1/workspaces/{env['workspace'].id}/project-templates/"
            f"{template['id']}/instantiate",
            json={"name": "Duplicates Copy"},
        )
        assert response.status_code == 201, response.text
        new_project_id = response.json()["project"]["id"]
        statuses = (await client.get(f"/api/v1/projects/{new_project_id}/statuses")).json()["items"]
        todo_rows = [status for status in statuses if status["name"] == "Todo"]
        assert len(todo_rows) == 2
        boards = (await client.get(f"/api/v1/projects/{new_project_id}/boards")).json()["items"]
        assert len([board for board in boards if board["name"] == "Board"]) == 2
        tasks = (await client.get(f"/api/v1/projects/{new_project_id}/tasks")).json()["items"]
        by_title = {task["title"]: task for task in tasks}
        assert by_title["In first"]["status_id"] != by_title["In second"]["status_id"]
        assert {task["status_id"] for task in tasks} == {status["id"] for status in todo_rows}
        assert by_title["In first"]["board_id"] != by_title["In second"]["board_id"]


async def test_task_template_validation_and_duplicate_tags(authed_client, db_session) -> None:
    env = await _env(db_session)
    library = f"/api/v1/workspaces/{env['workspace'].id}/task-templates"
    async with authed_client(env["owner"]) as client:
        created = await client.post(
            library,
            json={"name": "Tagged", "title": "Do it", "tag_names": ["dup", "dup", "bug"]},
        )
        assert created.status_code == 201, created.text
        template = created.json()
        assert template["tag_names"] == ["dup", "bug"]
        instantiated = await client.post(
            f"/api/v1/projects/{env['project'].id}/task-templates/{template['id']}/instantiate",
            json={},
        )
        assert instantiated.status_code == 201, instantiated.text
        detail = await client.get(f"/api/v1/tasks/{instantiated.json()['task']['id']}")
        assert [tag["name"] for tag in detail.json()["tags"]] == ["bug", "dup"]

        fetched = await client.get(f"{library}/{template['id']}")
        assert fetched.status_code == 200, fetched.text
        assert fetched.json()["name"] == "Tagged"
        patched = await client.patch(f"{library}/{template['id']}", json={"tag_names": ["x", "x"]})
        assert patched.status_code == 200, patched.text
        assert patched.json()["tag_names"] == ["x"]

        too_long = await client.patch(
            f"{library}/{template['id']}", json={"status_name": "x" * 101}
        )
        assert too_long.status_code == 422, too_long.text
        negative_create = await client.post(
            library, json={"name": "Negative", "title": "Do it", "estimate": -1}
        )
        assert negative_create.status_code == 422, negative_create.text
        negative_patch = await client.patch(f"{library}/{template['id']}", json={"estimate": -1})
        assert negative_patch.status_code == 422, negative_patch.text


async def test_task_template_instantiate_idempotency(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        template = (
            await client.post(
                f"/api/v1/workspaces/{env['workspace'].id}/task-templates",
                json={"name": "Idem task", "title": "Once"},
            )
        ).json()
        path = f"/api/v1/projects/{env['project'].id}/task-templates/{template['id']}/instantiate"
        first = await client.post(path, json={}, headers={"Idempotency-Key": "task-key-1"})
        assert first.status_code == 201, first.text
        second = await client.post(path, json={}, headers={"Idempotency-Key": "task-key-1"})
        assert second.status_code == 201, second.text
        assert second.headers.get("Idempotency-Replayed") == "true"
        assert second.json()["task"]["id"] == first.json()["task"]["id"]


async def test_project_template_instantiate_validation_and_archive(
    authed_client, db_session
) -> None:
    env = await _env(db_session)
    library = f"/api/v1/workspaces/{env['workspace'].id}/project-templates"
    async with authed_client(env["owner"]) as client:
        await _seed_source(client, env)
        template = (
            await client.post(library, json={"project_id": env["project"].id, "name": "Validated"})
        ).json()
        path = f"{library}/{template['id']}/instantiate"

        invalid_owner = await client.post(path, json={"owner_id": env["outsider"].id})
        assert invalid_owner.status_code == 422, invalid_owner.text
        invalid_prefix = await client.post(path, json={"key_prefix": "!!"})
        assert invalid_prefix.status_code == 422, invalid_prefix.text

        preserved = await client.post(
            path,
            json={
                "name": "Preserved",
                "owner_id": env["member"].id,
                "assignee_policy": "preserve",
            },
        )
        assert preserved.status_code == 201, preserved.text
        tasks = (
            await client.get(f"/api/v1/projects/{preserved.json()['project']['id']}/tasks")
        ).json()["items"]
        first = next(task for task in tasks if task["title"] == "First")
        assert first["assignee_id"] == env["member"].id

        archived = await client.patch(f"{library}/{template['id']}", json={"is_archived": True})
        assert archived.status_code == 200, archived.text
        refused = await client.post(path, json={"name": "Archived"})
        assert refused.status_code == 409, refused.text
        assert refused.json()["code"] == "template_archived"


async def test_project_template_list_is_paginated(authed_client, db_session) -> None:
    env = await _env(db_session)
    library = f"/api/v1/workspaces/{env['workspace'].id}/project-templates"
    async with authed_client(env["owner"]) as client:
        await _seed_source(client, env)
        for name in ("Alpha", "Beta", "Gamma"):
            saved = await client.post(library, json={"project_id": env["project"].id, "name": name})
            assert saved.status_code == 201, saved.text
        page = await client.get(f"{library}?limit=1&offset=1")
        assert page.status_code == 200, page.text
        assert [row["name"] for row in page.json()["items"]] == ["Beta"]
