"""Multiple assignees (E17): API, filters, inbox, authz, duplicate, export."""

from __future__ import annotations

import json

from sqlalchemy import delete

from app.models import ProjectMember
from tests.api_helpers import (
    add_project_member,
    add_workspace_member,
    create_seeded_project,
    create_user,
    create_workspace,
)


async def _env(db_session, *, name: str = "Assignees", prefix: str = "ASG"):
    owner = await create_user(db_session, f"owner-{name.lower()}")
    member = await create_user(db_session, f"member-{name.lower()}")
    co = await create_user(db_session, f"co-{name.lower()}")
    viewer = await create_user(db_session, f"viewer-{name.lower()}")
    outsider = await create_user(db_session, f"outsider-{name.lower()}")
    workspace = await create_workspace(db_session, name=name)
    for user, role in ((owner, "owner"), (member, "member"), (co, "member"), (viewer, "viewer")):
        await add_workspace_member(db_session, workspace, user, role)
    project, board, todo, doing, done = await create_seeded_project(
        db_session, workspace, name=f"{name} Project", key_prefix=prefix
    )
    for user, role in ((owner, "owner"), (member, "member"), (co, "member"), (viewer, "viewer")):
        await add_project_member(db_session, project, user, role)
    return {
        "owner": owner,
        "member": member,
        "co": co,
        "viewer": viewer,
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


def _by_id(assignees: list[dict]) -> dict[int, bool]:
    return {entry["user"]["id"]: entry["is_primary"] for entry in assignees}


async def test_create_assignees_keeps_assignee_id_as_primary(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        legacy = await _create(client, env, assignee_id=env["member"].id)
        assert legacy["assignee_id"] == env["member"].id
        assert legacy["assignee"]["id"] == env["member"].id
        assert _by_id(legacy["assignees"]) == {env["member"].id: True}

        multi = await _create(client, env, assignees=[env["member"].id, env["co"].id])
        assert multi["assignee_id"] == min(env["member"].id, env["co"].id)
        assert _by_id(multi["assignees"]) == {
            env["member"].id: multi["assignee_id"] == env["member"].id,
            env["co"].id: multi["assignee_id"] == env["co"].id,
        }

        explicit_primary = await _create(
            client,
            env,
            assignees=[env["member"].id, env["co"].id],
            assignee_id=env["co"].id,
        )
        assert explicit_primary["assignee_id"] == env["co"].id
        assert _by_id(explicit_primary["assignees"]) == {
            env["member"].id: False,
            env["co"].id: True,
        }

        unassigned = await _create(client, env)
        assert unassigned["assignees"] == [] and unassigned["assignee_id"] is None

        too_many = await client.post(
            f"/api/v1/projects/{env['project'].id}/tasks",
            json={"title": "Too many", "assignees": [env["member"].id] * 101},
        )
        assert too_many.status_code == 422

        outsider = await client.post(
            f"/api/v1/projects/{env['project'].id}/tasks",
            json={"title": "Nope", "assignees": [env["outsider"].id]},
        )
        assert outsider.status_code == 422
        assert outsider.json()["code"] == "not_project_member"
        assert any(entry["field"] == "assignees" for entry in outsider.json()["errors"])


async def test_patch_assignees_versions_and_primary_rules(authed_client, db_session) -> None:
    env = await _env(db_session, name="Patch")
    async with authed_client(env["owner"]) as client:
        task = await _create(client, env, assignee_id=env["member"].id)

        added = await client.patch(
            f"/api/v1/tasks/{task['id']}",
            json={"assignees": [env["member"].id, env["co"].id], "version": task["version"]},
        )
        assert added.status_code == 200, added.text
        body = added.json()
        assert body["version"] == task["version"] + 1
        assert body["assignee_id"] == env["member"].id
        assert set(_by_id(body["assignees"])) == {env["member"].id, env["co"].id}

        promoted = await client.patch(
            f"/api/v1/tasks/{task['id']}",
            json={"assignee_id": env["co"].id, "version": body["version"]},
        )
        assert promoted.status_code == 200, promoted.text
        assert promoted.json()["assignee_id"] == env["co"].id
        assert _by_id(promoted.json()["assignees"])[env["co"].id] is True

        stale = await client.patch(
            f"/api/v1/tasks/{task['id']}",
            json={"assignees": [], "version": task["version"]},
        )
        assert stale.status_code == 409
        assert stale.json()["code"] == "version_conflict"

        conflict = await client.patch(
            f"/api/v1/tasks/{task['id']}",
            json={
                "assignees": [env["member"].id],
                "assignee_id": env["co"].id,
                "version": promoted.json()["version"],
            },
        )
        assert conflict.status_code == 422
        assert conflict.json()["code"] == "assignee_not_in_assignees"

        cleared = await client.patch(
            f"/api/v1/tasks/{task['id']}",
            json={"assignee_id": None, "version": promoted.json()["version"]},
        )
        assert cleared.status_code == 200, cleared.text
        assert cleared.json()["assignees"] == []
        assert cleared.json()["assignee_id"] is None

        activity = (await client.get(f"/api/v1/tasks/{task['id']}/activity")).json()["items"]
        changed = [entry for entry in activity if entry["verb"] == "task.field_changed"]
        assert any("assignee_ids" in (entry["changes"] or {}) for entry in changed)
        assert any("assignee_id" in (entry["changes"] or {}) for entry in changed)


async def test_assignee_filter_search_and_my_tasks_include_co_assignees(
    authed_client, db_session
) -> None:
    env = await _env(db_session, name="Filters", prefix="FLT")
    async with authed_client(env["owner"]) as client:
        task = await _create(
            client,
            env,
            title="Shared work",
            assignee_id=env["member"].id,
            assignees=[env["member"].id, env["co"].id],
        )
    project_id = env["project"].id
    async with authed_client(env["co"]) as client:
        by_id = (
            await client.get(f"/api/v1/projects/{project_id}/tasks?assignee_id={env['member'].id}")
        ).json()["items"]
        assert [item["id"] for item in by_id] == [task["id"]]
        mine = (await client.get(f"/api/v1/projects/{project_id}/tasks?assignee_id=me")).json()[
            "items"
        ]
        assert [item["id"] for item in mine] == [task["id"]]
        search = (await client.get("/api/v1/search?q=Shared&assignee_id=me")).json()["items"]
        assert [item["task_id"] for item in search] == [task["id"]]
        search_other = (
            await client.get(f"/api/v1/search?q=Shared&assignee_id={env['member'].id}")
        ).json()["items"]
        assert [item["task_id"] for item in search_other] == [task["id"]]
        search_miss = (
            await client.get(f"/api/v1/search?q=Shared&assignee_id={env['viewer'].id}")
        ).json()["items"]
        assert search_miss == []

    async with authed_client(env["viewer"]) as client:
        viewer_list = (
            await client.get(f"/api/v1/projects/{project_id}/tasks?assignee_id=me")
        ).json()["items"]
        assert viewer_list == []
        columns = (
            await client.get(f"/api/v1/projects/{project_id}/boards/{env['board'].id}/columns")
        ).json()["columns"]
        task_ids = [item["id"] for column in columns for item in column["tasks"]]
        assert task["id"] in task_ids
        payload = next(
            item for column in columns for item in column["tasks"] if item["id"] == task["id"]
        )
        assert set(_by_id(payload["assignees"])) == {env["member"].id, env["co"].id}


async def test_assignee_subresource_writes_authz_and_version(authed_client, db_session) -> None:
    env = await _env(db_session, name="Writes")
    async with authed_client(env["owner"]) as client:
        task = await _create(client, env)
        assert task["version"] == 1

        first = await client.put(f"/api/v1/tasks/{task['id']}/assignees/{env['member'].id}")
        assert first.status_code == 204
        detail = (await client.get(f"/api/v1/tasks/{task['id']}")).json()
        assert detail["assignee_id"] == env["member"].id
        assert detail["version"] == 2
        assert _by_id(detail["assignees"]) == {env["member"].id: True}

        second = await client.put(f"/api/v1/tasks/{task['id']}/assignees/{env['co'].id}")
        assert second.status_code == 204
        detail = (await client.get(f"/api/v1/tasks/{task['id']}")).json()
        assert detail["version"] == 3
        assert _by_id(detail["assignees"]) == {env["member"].id: True, env["co"].id: False}

        repeat = await client.put(f"/api/v1/tasks/{task['id']}/assignees/{env['co'].id}")
        assert repeat.status_code == 204
        assert (await client.get(f"/api/v1/tasks/{task['id']}")).json()["version"] == 3

        primary = await client.post(f"/api/v1/tasks/{task['id']}/assignees/{env['co'].id}/primary")
        assert primary.status_code == 204
        detail = (await client.get(f"/api/v1/tasks/{task['id']}")).json()
        assert detail["assignee_id"] == env["co"].id
        assert _by_id(detail["assignees"]) == {env["member"].id: False, env["co"].id: True}

        removed = await client.delete(f"/api/v1/tasks/{task['id']}/assignees/{env['co'].id}")
        assert removed.status_code == 204
        detail = (await client.get(f"/api/v1/tasks/{task['id']}")).json()
        assert detail["assignee_id"] == env["member"].id
        assert _by_id(detail["assignees"]) == {env["member"].id: True}

        last = await client.delete(f"/api/v1/tasks/{task['id']}/assignees/{env['member'].id}")
        assert last.status_code == 204
        detail = (await client.get(f"/api/v1/tasks/{task['id']}")).json()
        assert detail["assignee_id"] is None
        assert detail["assignees"] == []

        missing = await client.post(
            f"/api/v1/tasks/{task['id']}/assignees/{env['viewer'].id}/primary"
        )
        assert missing.status_code == 404

        outsider_target = await client.put(
            f"/api/v1/tasks/{task['id']}/assignees/{env['outsider'].id}"
        )
        assert outsider_target.status_code == 422
        assert outsider_target.json()["code"] == "not_project_member"

    async with authed_client(env["viewer"]) as client:
        denied = await client.put(f"/api/v1/tasks/{task['id']}/assignees/{env['viewer'].id}")
        assert denied.status_code == 403
    async with authed_client(env["outsider"]) as client:
        hidden = await client.put(f"/api/v1/tasks/{task['id']}/assignees/{env['outsider'].id}")
        assert hidden.status_code == 404


async def test_patch_preserves_existing_non_member_assignees(authed_client, db_session) -> None:
    env = await _env(db_session, name="Preserve")
    async with authed_client(env["owner"]) as client:
        task = await _create(client, env, assignee_id=env["member"].id)

    # Remove the assignee's project membership: the assignment row stays (as it
    # does after an import or a member removal), but they are no longer
    # eligible for a NEW assignment.
    await db_session.execute(
        delete(ProjectMember).where(
            ProjectMember.project_id == env["project"].id,
            ProjectMember.user_id == env["member"].id,
        )
    )
    await db_session.commit()

    async with authed_client(env["owner"]) as client:
        # A primary-only change does not re-validate the existing set.
        promoted = await client.patch(
            f"/api/v1/tasks/{task['id']}",
            json={"assignee_id": env["co"].id, "version": task["version"]},
        )
        assert promoted.status_code == 200, promoted.text
        assert _by_id(promoted.json()["assignees"]) == {
            env["member"].id: False,
            env["co"].id: True,
        }

        # A set edit that keeps the non-member still succeeds...
        kept = await client.patch(
            f"/api/v1/tasks/{task['id']}",
            json={
                "assignees": [env["member"].id, env["co"].id],
                "version": promoted.json()["version"],
            },
        )
        assert kept.status_code == 200, kept.text

        # ...but a NEWLY added non-member is rejected.
        rejected = await client.patch(
            f"/api/v1/tasks/{task['id']}",
            json={
                "assignees": [env["member"].id, env["co"].id, env["outsider"].id],
                "version": kept.json()["version"],
            },
        )
        assert rejected.status_code == 422
        assert rejected.json()["code"] == "not_project_member"

        # An idempotent add of someone who lost access is still a 204 no-op.
        noop = await client.put(f"/api/v1/tasks/{task['id']}/assignees/{env['member'].id}")
        assert noop.status_code == 204


async def test_co_assignee_receives_inbox_entries(authed_client, db_session) -> None:
    env = await _env(db_session, name="Inbox")
    async with authed_client(env["owner"]) as client:
        task = await _create(client, env, assignee_id=env["member"].id)
        patched = await client.patch(
            f"/api/v1/tasks/{task['id']}",
            json={
                "assignees": [env["member"].id, env["co"].id],
                "version": task["version"],
            },
        )
        assert patched.status_code == 200, patched.text

    async with authed_client(env["co"]) as client:
        entries = (await client.get("/api/v1/inbox")).json()["items"]
        assert any(
            entry["task_id"] == task["id"] and entry["verb"] == "task.field_changed"
            for entry in entries
        )
    async with authed_client(env["outsider"]) as client:
        assert (await client.get("/api/v1/inbox")).json()["items"] == []


async def test_duplicate_and_export_carry_the_full_assignee_set(authed_client, db_session) -> None:
    env = await _env(db_session, name="Copy")
    async with authed_client(env["owner"]) as client:
        task = await _create(
            client,
            env,
            title="Original",
            assignees=[env["member"].id, env["co"].id],
            assignee_id=env["co"].id,
        )
        duplicate = await client.post(f"/api/v1/tasks/{task['id']}/duplicate")
        assert duplicate.status_code == 201, duplicate.text
        copied = duplicate.json()
        assert copied["assignee_id"] == env["co"].id
        assert _by_id(copied["assignees"]) == _by_id(task["assignees"])

        exported = await client.get(f"/api/v1/projects/{env['project'].id}/export?format=json")
        assert exported.status_code == 200, exported.text
        archive = exported.json()
        row = next(item for item in archive["tasks"] if item["id"] == task["id"])
        assert row["assignee_id"] == env["co"].id
        assert {item["user_id"]: item["is_primary"] for item in row["assignees"]} == {
            env["member"].id: False,
            env["co"].id: True,
        }
        exported_user_ids = {item["id"] for item in archive["users"]}
        assert {env["member"].id, env["co"].id} <= exported_user_ids

    # A round-trip import restores primary and co-assignees in a new project.
    async with authed_client(env["owner"]) as client:
        imported = await client.post(
            "/api/v1/projects/import",
            files={"file": ("archive.json", json.dumps(archive), "application/json")},
            data={"workspace_id": str(env["workspace"].id), "dry_run": "false"},
        )
        assert imported.status_code == 200, imported.text
        new_project_id = imported.json()["project"]["id"]
        tasks = (
            await client.get(
                f"/api/v1/projects/{new_project_id}/tasks?parent_task_id=none&limit=500"
            )
        ).json()["items"]
        imported_task = next(item for item in tasks if item["title"] == "Original")
        assert imported_task["assignee_id"] == env["co"].id
        assert _by_id(imported_task["assignees"]) == {
            env["member"].id: False,
            env["co"].id: True,
        }
