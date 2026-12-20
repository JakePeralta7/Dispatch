"""EAB-55: project export/import round trip.

The export envelope is exercised end to end through the API, then imported
back through the multipart endpoint: same-workspace and cross-workspace
round trips, dry-run no-write behavior, key/slug collision derivation, user
matching and user_map, version rejection, malformed/oversized uploads, auth
matrix, rollback, tag reuse, relation de-duplication, attachment metadata
(binaries excluded) and the project.imported audit event.
"""

from __future__ import annotations

import json
from datetime import datetime

import pytest
from sqlalchemy import func, select

import app.services.project_import as import_service
from app import __version__
from app.models import (
    ActivityEvent,
    Attachment,
    Comment,
    Project,
    ProjectTaskSequence,
    Tag,
    Task,
    TaskRelation,
    TaskStatus,
    TaskTag,
    TaskWatcher,
)
from tests.api_helpers import (
    add_project_member,
    add_workspace_member,
    create_seeded_project,
    create_user,
    create_workspace,
)
from tests.api_helpers import create_task as create_task_row

IMPORT_PATH = "/api/v1/projects/import"


def _doc(text: str) -> dict[str, object]:
    return {
        "root": {
            "type": "root",
            "children": [{"type": "paragraph", "children": [{"type": "text", "text": text}]}],
        }
    }


async def _env(db_session, *, name: str = "Import", prefix: str = "IMP"):
    owner = await create_user(db_session, f"owner-{name.lower()}")
    member = await create_user(db_session, f"member-{name.lower()}")
    viewer = await create_user(db_session, f"viewer-{name.lower()}")
    outsider = await create_user(db_session, f"outsider-{name.lower()}")
    workspace = await create_workspace(db_session, name=name)
    for user, role in ((owner, "owner"), (member, "member"), (viewer, "viewer")):
        await add_workspace_member(db_session, workspace, user, role)
    project, board, todo, doing, done = await create_seeded_project(
        db_session, workspace, name=f"{name} Project", key_prefix=prefix
    )
    for user, role in ((owner, "owner"), (member, "member"), (viewer, "viewer")):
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


async def _export(client, project_id: int) -> dict:
    response = await client.get(f"/api/v1/projects/{project_id}/export", params={"format": "json"})
    assert response.status_code == 200, response.text
    return response.json()


async def _seed_content(client, env) -> dict:
    project_id = env["project"].id
    parent = (
        await client.post(
            f"/api/v1/projects/{project_id}/tasks",
            json={
                "title": "Parent task",
                "description_json": _doc("parent body"),
                "assignee_id": env["member"].id,
            },
        )
    ).json()
    child = (
        await client.post(
            f"/api/v1/projects/{project_id}/tasks",
            json={"title": "Child task", "parent_task_id": parent["id"]},
        )
    ).json()
    other = (
        await client.post(f"/api/v1/projects/{project_id}/tasks", json={"title": "Other task"})
    ).json()
    tag = (
        await client.post(
            f"/api/v1/workspaces/{env['workspace'].id}/tags",
            json={"name": "import-tag", "color": "#ff0000"},
        )
    ).json()
    assert (await client.put(f"/api/v1/tasks/{parent['id']}/tags/{tag['id']}")).status_code == 204
    assert (
        await client.put(f"/api/v1/tasks/{parent['id']}/watchers/{env['member'].id}")
    ).status_code == 204
    comment = (
        await client.post(
            f"/api/v1/tasks/{parent['id']}/comments",
            json={"body_json": _doc("a comment")},
        )
    ).json()
    attachment = await client.post(
        f"/api/v1/tasks/{parent['id']}/attachments",
        files={"file": ("notes.txt", b"hello attachment", "text/plain")},
    )
    assert attachment.status_code == 201, attachment.text
    relation = await client.post(
        f"/api/v1/tasks/{parent['id']}/relations",
        json={"related_task_id": other["id"], "relation": "blocks"},
    )
    assert relation.status_code == 201, relation.text
    return {
        "parent": parent,
        "child": child,
        "other": other,
        "tag": tag,
        "comment": comment,
        "attachment": attachment.json(),
    }


async def _do_import(
    client,
    workspace_id: int,
    payload: dict | bytes,
    *,
    dry_run: bool = False,
    user_map: dict | None = None,
):
    content = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    data = {"workspace_id": str(workspace_id), "dry_run": "true" if dry_run else "false"}
    if user_map is not None:
        data["user_map"] = json.dumps(user_map)
    return await client.post(
        IMPORT_PATH,
        data=data,
        files={"file": ("export.json", content, "application/json")},
    )


async def _project_count(db_session, name: str | None = None) -> int:
    stmt = select(func.count()).select_from(Project)
    if name is not None:
        stmt = stmt.where(Project.name == name)
    return int(await db_session.scalar(stmt) or 0)


# --- export envelope -----------------------------------------------------------


async def test_export_envelope_is_versioned_and_lists_only_referenced_users(
    authed_client, db_session
) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        await _seed_content(client, env)
        body = await _export(client, env["project"].id)
        assert body["format_version"] == "1.0.0"
        assert body["app_version"] == __version__
        assert body["source_project_key"] == "IMP"
        exported_at = datetime.fromisoformat(body["exported_at"])
        assert exported_at.tzinfo is not None
        users = {user["id"]: user for user in body["users"]}
        assert set(users) == {env["owner"].id, env["member"].id}
        assert set(users[env["owner"].id]) == {"id", "username", "email", "display_name"}
        text = json.dumps(body)
        assert "password_hash" not in text
        assert "storage_key" not in text


# --- round trips ---------------------------------------------------------------


async def test_dry_run_writes_nothing_then_same_workspace_round_trip(
    authed_client, db_session
) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        seeded = await _seed_content(client, env)
        archive = await _export(client, env["project"].id)
        before = await _project_count(db_session)

        preview = await _do_import(client, env["workspace"].id, archive, dry_run=True)
        assert preview.status_code == 200, preview.text
        report = preview.json()
        assert report["dry_run"] is True
        assert report["valid"] is True
        assert report["project"] is None
        assert report["errors"] == []
        assert report["counts"] == {
            "statuses": 3,
            "boards": 1,
            "tasks": 2,
            "subtasks": 1,
            "tags_created": 0,
            "tags_reused": 1,
            "comments": 1,
            "attachments": 1,
            "relations": 1,
            "watchers": 1,
        }
        assert report["id_map"]["task_keys"] == {
            seeded["parent"]["key"]: "IMP2-1",
            seeded["child"]["key"]: "IMP2-2",
            seeded["other"]["key"]: "IMP2-3",
        }
        assert await _project_count(db_session) == before

        imported = await _do_import(client, env["workspace"].id, archive)
        assert imported.status_code == 200, imported.text
        result = imported.json()
        assert result["dry_run"] is False
        assert result["valid"] is True
        assert result["errors"] == []
        project = result["project"]
        assert project["id"] != env["project"].id
        assert project["name"] == "Import Project"
        assert project["key_prefix"] == "IMP2"
        assert project["slug"] == "import-project-2"
        assert project["workspace_id"] == env["workspace"].id
        assert project["role"] == "owner"

    new_project_id = project["id"]
    tasks = (
        await db_session.scalars(
            select(Task).where(Task.project_id == new_project_id).order_by(Task.task_number)
        )
    ).all()
    assert [task.task_number for task in tasks] == [1, 2, 3]
    by_title = {task.title: task for task in tasks}
    assert by_title["Child task"].parent_task_id == by_title["Parent task"].id
    assert by_title["Parent task"].assignee_id == env["member"].id
    assert by_title["Parent task"].creator_id == env["owner"].id
    comments = (
        await db_session.scalars(
            select(Comment).where(Comment.task_id == by_title["Parent task"].id)
        )
    ).all()
    assert [comment.body_text for comment in comments] == ["a comment"]
    attachments = (
        await db_session.scalars(
            select(Attachment).where(Attachment.task_id == by_title["Parent task"].id)
        )
    ).all()
    assert len(attachments) == 1
    assert attachments[0].storage_key is None
    assert attachments[0].filename == "notes.txt"
    relations = (
        await db_session.scalars(
            select(TaskRelation).where(TaskRelation.task_id.in_([task.id for task in tasks]))
        )
    ).all()
    assert len(relations) == 1
    watchers = (
        await db_session.scalars(
            select(TaskWatcher).where(TaskWatcher.task_id == by_title["Parent task"].id)
        )
    ).all()
    assert [watcher.user_id for watcher in watchers] == [env["member"].id]
    linked_tags = (
        await db_session.scalars(
            select(TaskTag).where(TaskTag.task_id == by_title["Parent task"].id)
        )
    ).all()
    assert len(linked_tags) == 1
    sequence = await db_session.get(ProjectTaskSequence, new_project_id)
    assert sequence is not None and sequence.next_number == 4
    audit = await db_session.scalar(
        select(ActivityEvent).where(
            ActivityEvent.project_id == new_project_id,
            ActivityEvent.verb == "project.imported",
        )
    )
    assert audit is not None and audit.actor_id == env["owner"].id


async def test_import_into_another_workspace_keeps_prefix_and_creates_tags(
    authed_client, db_session
) -> None:
    env = await _env(db_session)
    other_workspace = await create_workspace(db_session, name="Target")
    await add_workspace_member(db_session, other_workspace, env["owner"], "owner")
    async with authed_client(env["owner"]) as client:
        await _seed_content(client, env)
        archive = await _export(client, env["project"].id)
        response = await _do_import(client, other_workspace.id, archive)
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["valid"] is True
        assert result["counts"]["tags_created"] == 1
        assert result["counts"]["tags_reused"] == 0
        project = result["project"]
        assert project["key_prefix"] == "IMP"
        assert result["id_map"]["task_keys"] == {
            "IMP-1": "IMP-1",
            "IMP-2": "IMP-2",
            "IMP-3": "IMP-3",
        }
        assert project["workspace_id"] == other_workspace.id
    tag = await db_session.scalar(
        select(Tag).where(Tag.workspace_id == other_workspace.id, Tag.name == "import-tag")
    )
    assert tag is not None and tag.color == "#ff0000"


async def test_repeated_imports_derive_unique_prefixes_and_slugs(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        await _seed_content(client, env)
        archive = await _export(client, env["project"].id)
        first = (await _do_import(client, env["workspace"].id, archive)).json()
        second = (await _do_import(client, env["workspace"].id, archive)).json()
        assert first["project"]["key_prefix"] == "IMP2"
        assert second["project"]["key_prefix"] == "IMP3"
        assert first["project"]["slug"] == "import-project-2"
        assert second["project"]["slug"] == "import-project-3"
        assert second["project"]["id"] != first["project"]["id"]


# --- validation and versions ---------------------------------------------------


async def test_dry_run_reports_semantic_errors_and_real_import_is_422(
    authed_client, db_session
) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        await _seed_content(client, env)
        archive = await _export(client, env["project"].id)
        archive["tasks"][1]["task_number"] = archive["tasks"][0]["task_number"]
        before = await _project_count(db_session)
        preview = await _do_import(client, env["workspace"].id, archive, dry_run=True)
        assert preview.status_code == 200, preview.text
        report = preview.json()
        assert report["valid"] is False
        assert report["project"] is None
        assert "duplicate_task_number" in {error["code"] for error in report["errors"]}
        assert await _project_count(db_session) == before
        real = await _do_import(client, env["workspace"].id, archive)
        assert real.status_code == 422, real.text
        problem = real.json()
        assert problem["code"] == "import_invalid"
        assert problem["status"] == 422
        assert any(
            "duplicate_task_number" in detail
            for detail in problem["errors"][0]["detail"].split("; ")
        )


async def test_newer_major_missing_and_older_format_versions(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        await _seed_content(client, env)
        archive = await _export(client, env["project"].id)

        newer = dict(archive, format_version="2.0.0")
        preview = await _do_import(client, env["workspace"].id, newer, dry_run=True)
        assert preview.status_code == 200
        assert preview.json()["valid"] is False
        assert "format_version_unsupported" in {error["code"] for error in preview.json()["errors"]}
        assert (await _do_import(client, env["workspace"].id, newer)).status_code == 422

        missing = dict(archive)
        del missing["format_version"]
        preview = await _do_import(client, env["workspace"].id, missing, dry_run=True)
        assert preview.json()["valid"] is False
        assert "format_version_missing" in {error["code"] for error in preview.json()["errors"]}

        older = dict(archive, format_version="0.9.0")
        preview = await _do_import(client, env["workspace"].id, older, dry_run=True)
        assert preview.json()["valid"] is True
        assert "format_version_older" in {warning["code"] for warning in preview.json()["warnings"]}


async def test_malformed_json_size_cap_and_user_map_validation(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        malformed = await _do_import(client, env["workspace"].id, b"not json")
        assert malformed.status_code == 422
        assert malformed.json()["code"] == "import_invalid_json"

        oversized = b"{" + b" " * (10 * 1024 * 1024)
        too_big = await _do_import(client, env["workspace"].id, oversized)
        assert too_big.status_code == 413
        assert too_big.json()["code"] == "file_too_large"

        archive = await _export(client, env["project"].id)
        bad_map = await client.post(
            IMPORT_PATH,
            data={
                "workspace_id": str(env["workspace"].id),
                "user_map": "{not-json",
            },
            files={"file": ("export.json", json.dumps(archive).encode(), "application/json")},
        )
        assert bad_map.status_code == 422
        assert bad_map.json()["code"] == "import_invalid_user_map"

        broken_shape = dict(archive, tasks=[{"id": 1}])
        shape = await _do_import(client, env["workspace"].id, broken_shape)
        assert shape.status_code == 422
        assert shape.json()["code"] == "import_invalid"


async def test_import_authorization_matrix(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        archive = await _export(client, env["project"].id)
    async with authed_client(env["viewer"]) as viewer_client:
        denied = await _do_import(viewer_client, env["workspace"].id, archive)
        assert denied.status_code == 403, denied.text
    async with authed_client(env["outsider"]) as outsider_client:
        invisible = await _do_import(outsider_client, env["workspace"].id, archive)
        assert invisible.status_code == 404, invisible.text
        missing = await _do_import(outsider_client, 999_999, archive)
        assert missing.status_code == 404, missing.text


# --- users ---------------------------------------------------------------------


async def test_unmapped_users_warn_drop_optional_and_fallback_required(
    authed_client, db_session
) -> None:
    env = await _env(db_session)
    member_task = await create_task_row(
        db_session,
        env["project"],
        env["todo"],
        env["member"],
        number=50,
        title="Member-made",
    )
    other_workspace = await create_workspace(db_session, name="Users Target")
    await add_workspace_member(db_session, other_workspace, env["owner"], "owner")
    async with authed_client(env["owner"]) as client:
        await _seed_content(client, env)
        _ = member_task
        archive = await _export(client, env["project"].id)
        response = await _do_import(client, other_workspace.id, archive)
        assert response.status_code == 200, response.text
        report = response.json()
        assert report["valid"] is True
        codes = {warning["code"] for warning in report["warnings"]}
        assert {"assignee_dropped", "watcher_dropped", "creator_fallback"} <= codes
        assert str(env["member"].id) not in report["id_map"]["users"]
    imported = await db_session.get(Project, report["project"]["id"])
    assert imported is not None
    tasks = (await db_session.scalars(select(Task).where(Task.project_id == imported.id))).all()
    by_title = {task.title: task for task in tasks}
    assert by_title["Parent task"].assignee_id is None
    assert by_title["Parent task"].creator_id == env["owner"].id
    assert by_title["Member-made"].creator_id == env["owner"].id


async def test_user_map_overrides_default_matching(authed_client, db_session) -> None:
    env = await _env(db_session)
    target_workspace = await create_workspace(db_session, name="Mapped")
    await add_workspace_member(db_session, target_workspace, env["owner"], "owner")
    mapped = await create_user(db_session, "mapped-user")
    await add_workspace_member(db_session, target_workspace, mapped, "member")
    async with authed_client(env["owner"]) as client:
        await _seed_content(client, env)
        archive = await _export(client, env["project"].id)
        response = await _do_import(
            client,
            target_workspace.id,
            archive,
            user_map={env["member"].username: mapped.username},
        )
        assert response.status_code == 200, response.text
        report = response.json()
        assert report["valid"] is True
        assert report["id_map"]["users"][str(env["member"].id)] == mapped.id
    imported = await db_session.get(Project, report["project"]["id"])
    assert imported is not None
    parent = await db_session.scalar(
        select(Task).where(Task.project_id == imported.id, Task.title == "Parent task")
    )
    assert parent is not None and parent.assignee_id == mapped.id
    watcher = await db_session.scalar(
        select(TaskWatcher).where(
            TaskWatcher.task_id == parent.id, TaskWatcher.user_id == mapped.id
        )
    )
    assert watcher is not None


# --- repairs, de-duplication and safety -----------------------------------------


async def test_default_status_board_and_position_keys_are_repaired(
    authed_client, db_session
) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        await _seed_content(client, env)
        archive = await _export(client, env["project"].id)
        for status in archive["statuses"]:
            status["is_default"] = False
        for board in archive["boards"]:
            board["is_default"] = False
        for task in archive["tasks"]:
            task["position_key"] = "a0"
        response = await _do_import(client, env["workspace"].id, archive)
        assert response.status_code == 200, response.text
        report = response.json()
        codes = {warning["code"] for warning in report["warnings"]}
        assert {
            "status_default_repaired",
            "board_default_repaired",
            "position_keys_renormalised",
        } <= codes
        project_id = report["project"]["id"]
    statuses = (
        await db_session.scalars(select(TaskStatus).where(TaskStatus.project_id == project_id))
    ).all()
    assert len([status for status in statuses if status.is_default]) == 1
    tasks = (await db_session.scalars(select(Task).where(Task.project_id == project_id))).all()
    per_status: dict[int, list[str]] = {}
    for task in tasks:
        per_status.setdefault(task.status_id, []).append(task.position_key)
    for keys in per_status.values():
        assert len(set(keys)) == len(keys)


async def test_failure_rolls_back_every_write(authed_client, db_session, monkeypatch) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        await _seed_content(client, env)
        archive = await _export(client, env["project"].id)

        def boom(*args, **kwargs):
            raise RuntimeError("forced audit failure")

        monkeypatch.setattr(import_service, "record_activity", boom)
        before = await _project_count(db_session)
        # Starlette renders the 500 and re-raises the original error to the
        # transport, so the test observes the exception itself.
        with pytest.raises(RuntimeError, match="forced audit failure"):
            await _do_import(client, env["workspace"].id, archive)
        assert await _project_count(db_session) == before
        monkeypatch.undo()

        recovered = await _do_import(client, env["workspace"].id, archive)
        assert recovered.status_code == 200, recovered.text


async def test_import_preserves_timestamps_and_relation_dedupe(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        seeded = await _seed_content(client, env)
        archive = await _export(client, env["project"].id)
        # Both directions of the one stored relation are exported.
        parent_task = next(t for t in archive["tasks"] if t["id"] == seeded["parent"]["id"])
        other_task = next(t for t in archive["tasks"] if t["id"] == seeded["other"]["id"])
        assert [relation["direction"] for relation in parent_task["relations"]] == ["blocks"]
        assert [relation["direction"] for relation in other_task["relations"]] == ["blocked_by"]
        response = await _do_import(client, env["workspace"].id, archive)
        report = response.json()
        assert report["counts"]["relations"] == 1
    source_comment = seeded["comment"]
    project_id = report["project"]["id"]
    imported_comment = await db_session.scalar(
        select(Comment).join(Task, Task.id == Comment.task_id).where(Task.project_id == project_id)
    )
    assert imported_comment is not None
    assert imported_comment.created_at == datetime.fromisoformat(source_comment["created_at"])
