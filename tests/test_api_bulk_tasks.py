"""Bulk task operations: per-item outcomes, versions, undo and permissions."""

from __future__ import annotations

import asyncio

from sqlalchemy import delete
from sqlalchemy.exc import OperationalError

from app.models import ProjectMember, Tag
from app.services.tasks import bulk as bulk_module
from tests.api_helpers import (
    add_project_member,
    add_workspace_member,
    create_seeded_project,
    create_user,
    create_workspace,
)
from tests.api_helpers import create_task as create_task_row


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
    # code is omitted when the item succeeded (response_model_exclude_unset).
    return [(item["task_id"], item["outcome"], item.get("code")) for item in body["results"]]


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
        assert body["undo"]["fields"] == {
            "assignee_id": None,
            "assignees": [],
            "start_date": None,
        }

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
        assert [item.get("code") for item in body["results"]] == [
            None,
            "not_found",
            "not_found",
            "not_found",
        ]
        # The foreign task was not touched through the wrong project.
        untouched = (await client.get(f"/api/v1/tasks/{foreign['id']}")).json()
        assert untouched["priority"] == "none"
        # Failed items leave no activity behind (their savepoints rolled back).
        project_activity = (
            await client.get(f"/api/v1/projects/{env['project'].id}/activity")
        ).json()["items"]
        assert not any(
            entry["verb"] == "task.field_changed" and entry["task_id"] == deleted["id"]
            for entry in project_activity
        )
        other_activity = (await client.get(f"/api/v1/projects/{other_project.id}/activity")).json()[
            "items"
        ]
        assert not any(entry["verb"] == "task.field_changed" for entry in other_activity)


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
        first_undo = restored.json()["results"][0]["undo"]
        assert first_undo["operation"] == "delete"
        assert first_undo["expected_version"] is not None

        # The restore undo is a version-guarded delete: a stale guard is a
        # conflict, the current one deletes (and can be restored again).
        stale_undo = await _bulk(
            client,
            env,
            {
                "operation": "delete",
                "items": [{"task_id": first["id"], "expected_version": 1}],
            },
        )
        assert stale_undo.json()["results"][0]["outcome"] == "conflict"
        assert (await client.get(f"/api/v1/tasks/{first['id']}")).status_code == 200
        guarded = await _bulk(
            client,
            env,
            {
                "operation": "delete",
                "items": [
                    {
                        "task_id": first["id"],
                        "expected_version": first_undo["expected_version"],
                    }
                ],
            },
        )
        assert guarded.json()["succeeded"] == 1
        assert (await client.post(f"/api/v1/tasks/{first['id']}/restore")).status_code == 200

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


def test_bulk_update_fields_openapi_schema_is_fully_typed() -> None:
    from app.main import app

    schema = app.openapi()["components"]["schemas"]["BulkTaskUpdateFields"]
    assert set(schema.get("properties") or {}) == {
        "status_id",
        "assignee_id",
        "assignees",
        "priority",
        "due_date",
        "start_date",
        "add_tag_ids",
        "remove_tag_ids",
    }
    assert schema.get("additionalProperties") is not True


async def test_bulk_noop_update_has_no_undo_descriptor(authed_client, db_session) -> None:
    env = await _env(db_session, name="BulkNoop", prefix="BNO")
    async with authed_client(env["owner"]) as client:
        already_high = await _create(client, env, "Already high", priority="high")
        plain = await _create(client, env, "Plain")
        response = await _bulk(
            client,
            env,
            {
                "operation": "update",
                "fields": {"priority": "high"},
                "items": [{"task_id": already_high["id"]}, {"task_id": plain["id"]}],
            },
        )
        assert response.status_code == 200
        first, second = response.json()["results"]
        assert first["outcome"] == "success" and first["undo"] is None
        assert second["outcome"] == "success"
        assert second["undo"]["fields"] == {"priority": "none"}


async def test_bulk_item_override_wins_and_failed_tag_rolls_back(authed_client, db_session) -> None:
    env = await _env(db_session, name="BulkOverride", prefix="BOV")
    other_workspace = await create_workspace(db_session, name="Other Tags")
    foreign_tag = Tag(workspace_id=other_workspace.id, name="foreign")
    db_session.add(foreign_tag)
    await db_session.commit()
    async with authed_client(env["owner"]) as client:
        task = await _create(client, env, "Override")
        overridden = await _bulk(
            client,
            env,
            {
                "operation": "update",
                "fields": {"priority": "high"},
                "items": [{"task_id": task["id"], "fields": {"priority": "low"}}],
            },
        )
        assert overridden.json()["results"][0]["task"]["priority"] == "low"

        failed = await _bulk(
            client,
            env,
            {
                "operation": "update",
                "fields": {"priority": "urgent"},
                "items": [
                    {
                        "task_id": task["id"],
                        "fields": {"add_tag_ids": [foreign_tag.id]},
                    }
                ],
            },
        )
        assert failed.status_code == 200
        assert failed.json()["results"][0]["outcome"] == "error"
        assert failed.json()["results"][0]["code"] == "not_found"
        unchanged = (await client.get(f"/api/v1/tasks/{task['id']}")).json()
        # The whole item rolled back: neither the tag nor the base priority
        # change was applied.
        assert unchanged["priority"] == "low" and unchanged["tag_ids"] == []


async def test_bulk_tag_lists_are_capped(authed_client, db_session) -> None:
    env = await _env(db_session, name="BulkTagCap", prefix="BTC")
    async with authed_client(env["owner"]) as client:
        task = await _create(client, env, "Capped")
        response = await _bulk(
            client,
            env,
            {
                "operation": "update",
                "fields": {"add_tag_ids": list(range(1, 102))},
                "items": [{"task_id": task["id"]}],
            },
        )
        assert response.status_code == 422


async def test_bulk_prelocks_all_touched_columns_in_ascending_order(
    authed_client, db_session, monkeypatch
) -> None:
    env = await _env(db_session, name="BulkLocks", prefix="BLK")
    calls: list[list[int]] = []
    original = bulk_module._column_locks

    async def spy(db, project_id, status_ids):
        calls.append(sorted(set(status_ids)))
        await original(db, project_id, status_ids)

    monkeypatch.setattr(bulk_module, "_column_locks", spy)
    async with authed_client(env["owner"]) as client:
        todo_task = await _create(client, env, "Todo task")
        doing_task = await _create(client, env, "Doing task", status_id=env["doing"].id)
        response = await _bulk(
            client,
            env,
            {
                "operation": "move",
                "items": [
                    {"task_id": doing_task["id"], "status_id": env["todo"].id},
                    {"task_id": todo_task["id"], "status_id": env["done"].id},
                ],
            },
        )
        assert response.status_code == 200
        assert response.json()["succeeded"] == 2
    # One pre-lock for the whole request, covering every current and target
    # column, in ascending status id order.
    assert calls == [sorted({env["todo"].id, env["doing"].id, env["done"].id})]


async def test_bulk_item_deadlock_is_reported_as_retryable_error(
    authed_client, db_session, monkeypatch
) -> None:
    env = await _env(db_session, name="BulkDeadlock", prefix="BDL")

    class FakeOriginal(Exception):
        pgcode = "40P01"

    async def boom(*args, **kwargs):
        raise OperationalError("SELECT 1", {}, FakeOriginal())

    monkeypatch.setattr(bulk_module, "_apply_update_item", boom)
    async with authed_client(env["owner"]) as client:
        task = await _create(client, env, "Deadlocked")
        response = await _bulk(
            client,
            env,
            {
                "operation": "update",
                "fields": {"priority": "high"},
                "items": [{"task_id": task["id"]}],
            },
        )
        assert response.status_code == 200
        result = response.json()["results"][0]
        assert result["outcome"] == "error"
        assert result["code"] == "deadlock"
        assert "retry" in result["message"].lower()


async def test_concurrent_bulk_requests_in_opposite_order_both_succeed(
    authed_client, db_session
) -> None:
    env = await _env(db_session, name="BulkConcurrent", prefix="BCN")
    async with authed_client(env["owner"]) as client:
        first = await _create(client, env, "First")
        second = await _create(client, env, "Second")
        left, right = await asyncio.gather(
            _bulk(
                client,
                env,
                {
                    "operation": "update",
                    "fields": {"priority": "high"},
                    "items": [{"task_id": second["id"]}, {"task_id": first["id"]}],
                },
            ),
            _bulk(
                client,
                env,
                {
                    "operation": "update",
                    "fields": {"assignee_id": env["assignee"].id},
                    "items": [{"task_id": first["id"]}, {"task_id": second["id"]}],
                },
            ),
        )
    assert left.status_code == 200, left.text
    assert right.status_code == 200, right.text
    assert left.json()["succeeded"] == 2
    assert right.json()["succeeded"] == 2


async def test_bulk_accepts_the_item_cap_and_rejects_more(authed_client, db_session) -> None:
    env = await _env(db_session, name="BulkCap", prefix="BCP")
    ids = [
        (
            await create_task_row(
                db_session, env["project"], env["todo"], env["owner"], number=number
            )
        ).id
        for number in range(1, 101)
    ]
    async with authed_client(env["owner"]) as client:
        at_cap = await _bulk(
            client, env, {"operation": "delete", "items": [{"task_id": task_id} for task_id in ids]}
        )
        assert at_cap.status_code == 200
        assert at_cap.json()["succeeded"] == 100

        over_cap = await _bulk(
            client,
            env,
            {
                "operation": "delete",
                "items": [{"task_id": task_id} for task_id in [*ids, 999999]],
            },
        )
        assert over_cap.status_code == 422


async def test_bulk_status_respects_dependency_policy(authed_client, db_session) -> None:
    env = await _env(db_session, name="BulkDep", prefix="BDP")
    async with authed_client(env["owner"]) as client:
        blocker = await _create(client, env, "Blocker")
        blocked = await _create(client, env, "Blocked")
        relation = await client.post(
            f"/api/v1/tasks/{blocker['id']}/relations",
            json={"related_task_id": blocked["id"], "relation": "blocks"},
        )
        assert relation.status_code == 201, relation.text

        # Default warn policy: the item reports the coded warning and the row
        # is rolled back by its savepoint.
        warned = await _bulk(
            client,
            env,
            {
                "operation": "update",
                "fields": {"status_id": env["doing"].id},
                "items": [{"task_id": blocked["id"]}],
            },
        )
        assert warned.status_code == 200, warned.text
        warning_item = warned.json()["results"][0]
        assert (warning_item["outcome"], warning_item["code"]) == (
            "conflict",
            "task_blocked_warning",
        )
        assert (await client.get(f"/api/v1/tasks/{blocked['id']}")).json()["status_id"] == env[
            "todo"
        ].id

        acknowledged = await _bulk(
            client,
            env,
            {
                "operation": "update",
                "fields": {"status_id": env["doing"].id},
                "items": [{"task_id": blocked["id"], "acknowledge_blockers": True}],
            },
        )
        assert acknowledged.json()["results"][0]["outcome"] == "success"

        project = await client.patch(
            f"/api/v1/projects/{env['project'].id}",
            json={"dependency_enforcement": "block"},
        )
        assert project.status_code == 200, project.text
        back = await _bulk(
            client,
            env,
            {
                "operation": "update",
                "fields": {"status_id": env["todo"].id},
                "items": [{"task_id": blocked["id"]}],
            },
        )
        assert back.json()["results"][0]["outcome"] == "success"
        hard = await _bulk(
            client,
            env,
            {
                "operation": "move",
                "items": [
                    {
                        "task_id": blocked["id"],
                        "status_id": env["doing"].id,
                        "acknowledge_blockers": True,
                    }
                ],
            },
        )
        hard_item = hard.json()["results"][0]
        assert (hard_item["outcome"], hard_item["code"]) == ("conflict", "task_blocked")

        assert (
            await client.patch(
                f"/api/v1/projects/{env['project'].id}",
                json={"dependency_enforcement": "off"},
            )
        ).status_code == 200
        free = await _bulk(
            client,
            env,
            {
                "operation": "move",
                "items": [{"task_id": blocked["id"], "status_id": env["doing"].id}],
            },
        )
        assert free.json()["results"][0]["outcome"] == "success"


async def test_bulk_completion_and_delete_emit_unblock_notices(authed_client, db_session) -> None:
    env = await _env(db_session, name="BulkUnblock", prefix="BUN")
    async with authed_client(env["owner"]) as client:
        blocker = await _create(client, env, "Blocker")
        blocked = await _create(client, env, "Blocked")
        assert (
            await client.post(
                f"/api/v1/tasks/{blocker['id']}/relations",
                json={"related_task_id": blocked["id"], "relation": "blocks"},
            )
        ).status_code == 201

        completed = await _bulk(
            client,
            env,
            {
                "operation": "update",
                "fields": {"status_id": env["done"].id},
                "items": [{"task_id": blocker["id"]}],
            },
        )
        assert completed.json()["results"][0]["outcome"] == "success"
        entries = await _activity(client, blocked["id"])
        assert [entry["verb"] for entry in entries].count("task.unblocked") == 1

        # Deleting the already-done blocker must not emit a second notice.
        deleted = await _bulk(
            client,
            env,
            {"operation": "delete", "items": [{"task_id": blocker["id"]}]},
        )
        assert deleted.json()["results"][0]["outcome"] == "success"
        entries = await _activity(client, blocked["id"])
        assert [entry["verb"] for entry in entries].count("task.unblocked") == 1

        # An unfinished blocker deleted in bulk unblocks its target.
        other_blocker = await _create(client, env, "Other blocker")
        other_blocked = await _create(client, env, "Other blocked")
        assert (
            await client.post(
                f"/api/v1/tasks/{other_blocker['id']}/relations",
                json={"related_task_id": other_blocked["id"], "relation": "blocks"},
            )
        ).status_code == 201
        removed = await _bulk(
            client,
            env,
            {"operation": "delete", "items": [{"task_id": other_blocker["id"]}]},
        )
        assert removed.json()["results"][0]["outcome"] == "success"
        entries = await _activity(client, other_blocked["id"])
        assert [entry["verb"] for entry in entries].count("task.unblocked") == 1


async def test_bulk_assignee_undo_restores_the_full_set(authed_client, db_session) -> None:
    env = await _env(db_session, name="BulkUndo", prefix="BUN")
    async with authed_client(env["owner"]) as client:
        task = await _create(client, env, "Collaborate")
        changed = await _bulk(
            client,
            env,
            {
                "operation": "update",
                "fields": {
                    "assignees": [env["assignee"].id, env["member"].id],
                    "assignee_id": env["assignee"].id,
                },
                "items": [{"task_id": task["id"]}],
            },
        )
        assert changed.status_code == 200, changed.text
        result = changed.json()["results"][0]
        assert result["outcome"] == "success"
        assert result["task"]["assignee_id"] == env["assignee"].id
        assert {entry["user"]["id"] for entry in result["task"]["assignees"]} == {
            env["assignee"].id,
            env["member"].id,
        }
        undo = result["undo"]
        assert undo["fields"]["assignees"] == []
        assert undo["fields"]["assignee_id"] is None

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
        reverted_task = reverted.json()["results"][0]["task"]
        assert reverted_task["assignee_id"] is None
        assert reverted_task["assignees"] == []


async def test_bulk_assignee_preserves_non_member_and_rejects_new_ones(
    authed_client, db_session
) -> None:
    env = await _env(db_session, name="BulkKeep", prefix="BKP")
    async with authed_client(env["owner"]) as client:
        task = await _create(client, env, "Kept", assignee_id=env["assignee"].id)

    await db_session.execute(
        delete(ProjectMember).where(
            ProjectMember.project_id == env["project"].id,
            ProjectMember.user_id == env["assignee"].id,
        )
    )
    await db_session.commit()

    async with authed_client(env["owner"]) as client:
        kept = await _bulk(
            client,
            env,
            {
                "operation": "update",
                "fields": {
                    "assignees": [env["assignee"].id, env["member"].id],
                    "assignee_id": env["member"].id,
                },
                "items": [{"task_id": task["id"], "expected_version": task["version"]}],
            },
        )
        assert kept.status_code == 200, kept.text
        kept_task = kept.json()["results"][0]["task"]
        assert kept_task["assignee_id"] == env["member"].id
        assert {entry["user"]["id"] for entry in kept_task["assignees"]} == {
            env["assignee"].id,
            env["member"].id,
        }

        rejected = await _bulk(
            client,
            env,
            {
                "operation": "update",
                "fields": {"assignees": [env["assignee"].id, env["outsider"].id]},
                "items": [{"task_id": task["id"], "expected_version": kept_task["version"]}],
            },
        )
        assert rejected.status_code == 200, rejected.text
        item = rejected.json()["results"][0]
        assert item["outcome"] == "error"
        assert item["code"] == "not_project_member"


async def test_bulk_delete_and_restore_keep_assignees(authed_client, db_session) -> None:
    env = await _env(db_session, name="BulkDelete", prefix="BDL")
    async with authed_client(env["owner"]) as client:
        task = await _create(
            client,
            env,
            "Deleted with collaborators",
            assignees=[env["assignee"].id, env["member"].id],
            assignee_id=env["member"].id,
        )
        deleted = await _bulk(
            client,
            env,
            {"operation": "delete", "items": [{"task_id": task["id"]}]},
        )
        assert deleted.status_code == 200, deleted.text
        undo = deleted.json()["results"][0]["undo"]
        assert undo["operation"] == "restore"
        assert (await client.get(f"/api/v1/tasks/{task['id']}")).status_code == 404

        restored = await _bulk(
            client,
            env,
            {
                "operation": "restore",
                "items": [{"task_id": undo["task_id"]}],
            },
        )
        assert restored.status_code == 200, restored.text
        restored_task = restored.json()["results"][0]["task"]
        assert restored_task["assignee_id"] == env["member"].id
        assert {entry["user"]["id"] for entry in restored_task["assignees"]} == {
            env["assignee"].id,
            env["member"].id,
        }


async def test_bulk_assignee_on_milestone_and_blocked_task_keeps_state(
    authed_client, db_session
) -> None:
    env = await _env(db_session, name="BulkDeps", prefix="BDP")
    async with authed_client(env["owner"]) as client:
        blocker = await _create(client, env, "Blocker")
        blocked = await _create(
            client, env, "Blocked milestone", due_date="2026-12-31", is_milestone=True
        )
        relation = await client.post(
            f"/api/v1/tasks/{blocker['id']}/relations",
            json={"related_task_id": blocked["id"], "relation": "blocks"},
        )
        assert relation.status_code == 201, relation.text

        updated = await _bulk(
            client,
            env,
            {
                "operation": "update",
                "fields": {"assignee_id": env["assignee"].id},
                "items": [{"task_id": blocked["id"], "expected_version": blocked["version"]}],
            },
        )
        assert updated.status_code == 200, updated.text
        body = updated.json()["results"][0]
        assert body["outcome"] == "success"
        assert body["task"]["is_milestone"] is True
        assert body["task"]["is_blocked"] is True
        assert body["task"]["assignee_id"] == env["assignee"].id
        assert [entry["user"]["id"] for entry in body["task"]["assignees"]] == [env["assignee"].id]
