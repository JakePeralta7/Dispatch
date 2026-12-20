"""Bulk task operations: per-item outcomes, versions, undo and permissions."""

from __future__ import annotations

from tests.api_helpers import (
    add_project_member,
    add_workspace_member,
    create_seeded_project,
    create_user,
    create_workspace,
)


async def _env(db_session, *, name: str = "Bulk", prefix: str = "BLK"):
    owner = await create_user(db_session, f"owner-{name.lower()}")
    member = await create_user(db_session, f"member-{name.lower()}")
    viewer = await create_user(db_session, f"viewer-{name.lower()}")
    assignee = await create_user(db_session, f"assignee-{name.lower()}")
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
    ):
        await add_project_member(db_session, project, user, role)
    return {
        "owner": owner,
        "member": member,
        "viewer": viewer,
        "assignee": assignee,
        "outsider": outsider,
        "workspace": workspace,
        "project": project,
        "board": board,
        "todo": todo,
        "doing": doing,
        "done": done,
    }


async def _create(client, env, title: str, **fields) -> dict:
    fields.setdefault("title", title)
    response = await client.post(f"/api/v1/projects/{env['project'].id}/tasks", json=fields)
    assert response.status_code == 201, response.text
    return response.json()


async def _bulk(client, env, payload: dict):
    return await client.post(f"/api/v1/projects/{env['project'].id}/tasks/bulk", json=payload)


def _outcomes(body: dict) -> list[tuple[int, str, str | None]]:
    return [(item["task_id"], item["outcome"], item["code"]) for item in body["results"]]


async def _activity(client, task_id: int) -> list[dict]:
    response = await client.get(f"/api/v1/tasks/{task_id}/activity")
    assert response.status_code == 200, response.text
    return response.json()["items"]


async def test_bulk_update_fields_activity_and_undo(authed_client, db_session) -> None:
    env = await _env(db_session, name="BulkUpdate", prefix="BUP")
    async with authed_client(env["owner"]) as client:
        first = await _create(client, env, "First")
        second = await _create(client, env, "Second")
        third = await _create(client, env, "Third")

        response = await _bulk(
            client,
            env,
            {
                "operation": "update",
                "fields": {"priority": "high", "due_date": "2026-12-31"},
                "items": [
                    {"task_id": first["id"]},
                    {"task_id": second["id"], "expected_version": 99},
                    {"task_id": third["id"], "expected_version": third["version"]},
                ],
            },
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["operation"] == "update"
        assert body["succeeded"] == 2 and body["conflicts"] == 1 and body["failed"] == 0
        assert _outcomes(body) == [
            (first["id"], "success", None),
            (second["id"], "conflict", "version_conflict"),
            (third["id"], "success", None),
        ]
        by_id = {item["task_id"]: item for item in body["results"]}
        assert by_id[second["id"]]["current_version"] == second["version"]
        assert by_id[first["id"]]["task"]["priority"] == "high"
        assert by_id[first["id"]]["task"]["due_date"] == "2026-12-31"
        assert by_id[first["id"]]["task"]["version"] == first["version"] + 1
        # The conflict left the row untouched.
        stale = await client.get(f"/api/v1/tasks/{second['id']}")
        assert stale.json()["priority"] == "none" and stale.json()["version"] == second["version"]

        entries = [
            entry
            for entry in await _activity(client, first["id"])
            if entry["verb"] == "task.field_changed"
        ]
        assert entries[-1]["changes"] == {
            "priority": ["none", "high"],
            "due_date": [None, "2026-12-31"],
        }

        undo = by_id[first["id"]]["undo"]
        assert undo["operation"] == "update"
        assert undo["fields"] == {"priority": "none", "due_date": None}
        reverted = await _bulk(
            client,
            env,
            {
                "operation": "update",
                "items": [
                    {
                        "task_id": undo["task_id"],
                        "expected_version": undo["expected_version"],
                        "fields": undo["fields"],
                    }
                ],
            },
        )
        assert reverted.status_code == 200
        assert reverted.json()["succeeded"] == 1
        restored = (await client.get(f"/api/v1/tasks/{first['id']}")).json()
        assert restored["priority"] == "none" and restored["due_date"] is None


async def test_bulk_update_status_goes_through_the_transition_owner(
    authed_client, db_session
) -> None:
    env = await _env(db_session, name="BulkStatus", prefix="BST")
    async with authed_client(env["owner"]) as client:
        task = await _create(client, env, "Finish me")
        assert task["completed_at"] is None
        done = await _bulk(
            client,
            env,
            {
                "operation": "update",
                "fields": {"status_id": env["done"].id},
                "items": [{"task_id": task["id"]}],
            },
        )
        assert done.status_code == 200
        done_task = done.json()["results"][0]["task"]
        assert done_task["status_id"] == env["done"].id
        assert done_task["completed_at"] is not None

        reopened = await _bulk(
            client,
            env,
            {
                "operation": "update",
                "fields": {"status_id": env["todo"].id},
                "items": [{"task_id": task["id"], "expected_version": done_task["version"]}],
            },
        )
        assert reopened.status_code == 200
        assert reopened.json()["results"][0]["task"]["completed_at"] is None

        # A stale expected_version cannot change the status.
        stale = await _bulk(
            client,
            env,
            {
                "operation": "update",
                "fields": {"status_id": env["done"].id},
                "items": [{"task_id": task["id"], "expected_version": 1}],
            },
        )
        assert stale.json()["results"][0]["outcome"] == "conflict"
        current = (await client.get(f"/api/v1/tasks/{task['id']}")).json()
        assert current["status_id"] == env["todo"].id


async def test_bulk_update_assignee_and_dates_can_be_cleared(authed_client, db_session) -> None:
    env = await _env(db_session, name="BulkAssign", prefix="BAS")
    async with authed_client(env["owner"]) as client:
        task = await _create(client, env, "Assign me")
        assigned = await _bulk(
            client,
            env,
            {
                "operation": "update",
                "fields": {"assignee_id": env["assignee"].id, "start_date": "2026-12-01"},
                "items": [{"task_id": task["id"], "expected_version": task["version"]}],
            },
        )
        body = assigned.json()["results"][0]
        assert body["outcome"] == "success"
        assert body["task"]["assignee_id"] == env["assignee"].id
        assert body["task"]["start_date"] == "2026-12-01"
        assert body["undo"]["fields"] == {"assignee_id": None, "start_date": None}

        cleared = await _bulk(
            client,
            env,
            {
                "operation": "update",
                "fields": {"assignee_id": None, "start_date": None},
                "items": [{"task_id": task["id"], "expected_version": body["task"]["version"]}],
            },
        )
        cleared_task = cleared.json()["results"][0]["task"]
        assert cleared_task["assignee"] is None and cleared_task["assignee_id"] is None
        assert cleared_task["start_date"] is None


async def test_bulk_tags_add_remove_and_overlap(authed_client, db_session) -> None:
    env = await _env(db_session, name="BulkTags", prefix="BTG")
    async with authed_client(env["owner"]) as client:
        task = await _create(client, env, "Tagged")
        made = await client.post(
            f"/api/v1/workspaces/{env['workspace'].id}/tags", json={"name": "bug"}
        )
        tag_id = made.json()["id"]
        other = await client.post(
            f"/api/v1/workspaces/{env['workspace'].id}/tags", json={"name": "ops"}
        )
        other_id = other.json()["id"]

        added = await _bulk(
            client,
            env,
            {
                "operation": "update",
                "fields": {"add_tag_ids": [tag_id, other_id]},
                "items": [{"task_id": task["id"]}],
            },
        )
        assert added.status_code == 200
        result = added.json()["results"][0]
        assert result["outcome"] == "success"
        assert sorted(result["task"]["tag_ids"]) == sorted([tag_id, other_id])
        assert result["task"]["version"] == task["version"]  # tags are not versioned
        assert result["undo"]["fields"] == {"remove_tag_ids": sorted([tag_id, other_id])}

        removed = await _bulk(
            client,
            env,
            {
                "operation": "update",
                "fields": {"remove_tag_ids": [tag_id]},
                "items": [{"task_id": task["id"]}],
            },
        )
        assert removed.json()["results"][0]["task"]["tag_ids"] == [other_id]
        verbs = [
            entry["verb"]
            for entry in await _activity(client, task["id"])
            if entry["verb"].startswith("task.tag_")
        ]
        assert verbs == ["task.tag_added", "task.tag_added", "task.tag_removed"]

        overlap = await _bulk(
            client,
            env,
            {
                "operation": "update",
                "fields": {"add_tag_ids": [tag_id], "remove_tag_ids": [tag_id]},
                "items": [{"task_id": task["id"]}],
            },
        )
        assert overlap.status_code == 422
        assert overlap.json()["code"] == "tag_ids_overlap"


async def test_bulk_partial_failures_are_explicit(authed_client, db_session) -> None:
    env = await _env(db_session, name="BulkPartial", prefix="BPT")
    other_project, _b, other_todo, _d, _d2 = await create_seeded_project(
        db_session, env["workspace"], name="Other", key_prefix="OTH"
    )
    async with authed_client(env["owner"]) as client:
        live = await _create(client, env, "Live")
        deleted = await _create(client, env, "Deleted")
        assert (await client.delete(f"/api/v1/tasks/{deleted['id']}")).status_code == 204
        foreign = await _create(
            client,
            {"project": other_project},
            "Foreign",
            status_id=other_todo.id,
        )

        response = await _bulk(
            client,
            env,
            {
                "operation": "update",
                "fields": {"priority": "low"},
                "items": [
                    {"task_id": live["id"]},
                    {"task_id": 999999},
                    {"task_id": deleted["id"]},
                    {"task_id": foreign["id"]},
                ],
            },
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["succeeded"] == 1 and body["failed"] == 3 and body["conflicts"] == 0
        assert [item["code"] for item in body["results"]] == [
            None,
            "not_found",
            "not_found",
            "not_found",
        ]
        # The foreign task was not touched through the wrong project.
        untouched = (await client.get(f"/api/v1/tasks/{foreign['id']}")).json()
        assert untouched["priority"] == "none"


async def test_bulk_permissions_and_visibility(authed_client, db_session) -> None:
    env = await _env(db_session, name="BulkPerms", prefix="BPM")
    async with authed_client(env["owner"]) as client:
        task = await _create(client, env, "Guarded")
    payload = {
        "operation": "update",
        "fields": {"priority": "high"},
        "items": [{"task_id": task["id"]}],
    }
    async with authed_client(env["viewer"]) as client:
        denied = await _bulk(client, env, payload)
        assert denied.status_code == 403
        assert denied.json()["code"] == "forbidden"
    async with authed_client(env["outsider"]) as client:
        hidden = await _bulk(client, env, payload)
        assert hidden.status_code == 404
        assert hidden.json()["code"] == "not_found"


async def test_bulk_delete_restore_and_soft_delete_rules(authed_client, db_session) -> None:
    env = await _env(db_session, name="BulkDelete", prefix="BDL")
    async with authed_client(env["member"]) as client:
        first = await _create(client, env, "First")
        second = await _create(client, env, "Second")
        parent = await _create(client, env, "Parent")
        child = await _create(client, env, "Child", parent_task_id=parent["id"])

        deleted = await _bulk(
            client,
            env,
            {"operation": "delete", "items": [{"task_id": first["id"]}, {"task_id": second["id"]}]},
        )
        assert deleted.status_code == 200
        body = deleted.json()
        assert body["succeeded"] == 2
        assert [item["undo"]["operation"] for item in body["results"]] == ["restore", "restore"]
        listed = [
            item["id"]
            for item in (await client.get(f"/api/v1/projects/{env['project'].id}/tasks")).json()[
                "items"
            ]
        ]
        assert first["id"] not in listed and second["id"] not in listed

        restored = await _bulk(
            client,
            env,
            {
                "operation": "restore",
                "items": [{"task_id": first["id"]}, {"task_id": second["id"]}],
            },
        )
        assert restored.status_code == 200
        assert restored.json()["succeeded"] == 2

        live_restore = await _bulk(
            client, env, {"operation": "restore", "items": [{"task_id": first["id"]}]}
        )
        assert live_restore.json()["results"][0]["outcome"] == "conflict"
        assert live_restore.json()["results"][0]["code"] == "not_deleted"

        assert (await client.delete(f"/api/v1/tasks/{child['id']}")).status_code == 204
        assert (await client.delete(f"/api/v1/tasks/{parent['id']}")).status_code == 204
        blocked = await _bulk(
            client, env, {"operation": "restore", "items": [{"task_id": child["id"]}]}
        )
        assert blocked.json()["results"][0]["outcome"] == "conflict"
        assert blocked.json()["results"][0]["code"] == "parent_deleted"

        # Bulk delete of an already deleted task is an item-level not_found.
        twice = await _bulk(
            client, env, {"operation": "delete", "items": [{"task_id": parent["id"]}]}
        )
        assert twice.json()["results"][0]["outcome"] == "error"
        assert twice.json()["results"][0]["code"] == "not_found"


async def test_bulk_move_positions_conflicts_and_neighbours(authed_client, db_session) -> None:
    env = await _env(db_session, name="BulkMove", prefix="BMV")
    async with authed_client(env["owner"]) as client:
        first = await _create(client, env, "First")
        second = await _create(client, env, "Second")
        anchor = await _create(client, env, "Anchor", status_id=env["doing"].id)

        moved = await _bulk(
            client,
            env,
            {
                "operation": "move",
                "items": [
                    {"task_id": first["id"], "status_id": env["doing"].id},
                    {"task_id": second["id"], "status_id": env["doing"].id},
                    {"task_id": anchor["id"], "status_id": env["doing"].id, "expected_version": 99},
                ],
            },
        )
        assert moved.status_code == 200
        body = moved.json()
        assert body["succeeded"] == 2 and body["conflicts"] == 1
        doing_titles = [
            item["title"]
            for item in (
                await client.get(f"/api/v1/projects/{env['project'].id}/tasks?parent_task_id=none")
            ).json()["items"]
            if item["status_id"] == env["doing"].id
        ]
        assert doing_titles == ["Anchor", "First", "Second"]
        undo = body["results"][0]["undo"]
        assert undo["operation"] == "update"
        assert undo["fields"] == {"status_id": env["todo"].id}

        # Invalid neighbour is an item-level validation error, not a 500.
        bad_neighbour = await _bulk(
            client,
            env,
            {
                "operation": "move",
                "items": [
                    {
                        "task_id": anchor["id"],
                        "status_id": env["todo"].id,
                        "before_task_id": 999999,
                    }
                ],
            },
        )
        assert bad_neighbour.status_code == 200
        assert bad_neighbour.json()["results"][0]["outcome"] == "error"
        assert bad_neighbour.json()["results"][0]["code"] == "invalid_position"


async def test_bulk_request_validation(authed_client, db_session) -> None:
    env = await _env(db_session, name="BulkValid", prefix="BVL")
    async with authed_client(env["owner"]) as client:
        task = await _create(client, env, "Only")
        empty = await _bulk(client, env, {"operation": "delete", "items": []})
        assert empty.status_code == 422

        duplicate = await _bulk(
            client,
            env,
            {
                "operation": "delete",
                "items": [{"task_id": task["id"]}, {"task_id": task["id"]}],
            },
        )
        assert duplicate.status_code == 422
        assert duplicate.json()["code"] == "duplicate_task_ids"

        too_many = await _bulk(
            client,
            env,
            {"operation": "delete", "items": [{"task_id": index} for index in range(1, 102)]},
        )
        assert too_many.status_code == 422

        bad_status = await _bulk(
            client,
            env,
            {
                "operation": "update",
                "fields": {"status_id": 999999},
                "items": [{"task_id": task["id"]}],
            },
        )
        assert bad_status.status_code == 422
        assert bad_status.json()["code"] == "invalid_status"

        bad_assignee = await _bulk(
            client,
            env,
            {
                "operation": "update",
                "fields": {"assignee_id": env["outsider"].id},
                "items": [{"task_id": task["id"]}],
            },
        )
        assert bad_assignee.status_code == 422
        assert bad_assignee.json()["code"] == "not_project_member"

        no_fields = await _bulk(
            client, env, {"operation": "update", "items": [{"task_id": task["id"]}]}
        )
        assert no_fields.status_code == 200
        assert no_fields.json()["results"][0]["outcome"] == "error"
        assert no_fields.json()["results"][0]["code"] == "no_fields"
