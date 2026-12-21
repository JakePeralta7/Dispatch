"""EAB-55: project export/import round trip.

The export envelope is exercised end to end through the API, then imported
back through the multipart endpoint: same-workspace and cross-workspace
round trips, dry-run no-write behavior, key/slug collision derivation, user
matching and user_map, version rejection, malformed/oversized uploads, auth
matrix, rollback, tag reuse, relation de-duplication, attachment metadata
(binaries excluded) and the project.imported audit event.
"""

from __future__ import annotations

import copy
import json
from datetime import datetime

import pytest
from sqlalchemy import func, select

import app.services.project_import as import_service
from app import __version__
from app.models import (
    ActivityEvent,
    Attachment,
    Board,
    Comment,
    CommentMention,
    CommentReaction,
    Project,
    ProjectTaskSequence,
    Tag,
    Task,
    TaskApproval,
    TaskApprovalApprover,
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
        assert body["format_version"] == "1.1.0"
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
        assert "project_access_not_granted" in {warning["code"] for warning in report["warnings"]}
        assert report["counts"] == {
            "statuses": 3,
            "boards": 1,
            "tasks": 2,
            "subtasks": 1,
            "tags_created": 0,
            "tags_reused": 1,
            "comments": 1,
            "attachments": 1,
            "time_entries": 0,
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


async def test_import_restores_approval_state_and_approvers(authed_client, db_session) -> None:
    env = await _env(db_session, name="ApprovalExport", prefix="APX")
    async with authed_client(env["owner"]) as client:
        created = await client.post(
            f"/api/v1/projects/{env['project'].id}/tasks", json={"title": "Needs approval"}
        )
        assert created.status_code == 201, created.text
        task = created.json()
        requested = await client.post(
            f"/api/v1/tasks/{task['id']}/approval/request",
            json={
                "approver_ids": [env["member"].id],
                "policy": "all",
                "note": "Please sign",
                "expected_version": task["version"],
            },
        )
        assert requested.status_code == 200, requested.text
        archive = await _export(client, env["project"].id)
        exported = next(row for row in archive["tasks"] if row["key"] == task["key"])
        assert exported["approval"]["state"] == "pending"
        assert exported["approval"]["policy"] == "all"
        assert exported["approval"]["approvers"][0]["user_id"] == env["member"].id
        response = await _do_import(client, env["workspace"].id, archive)
        assert response.status_code == 200, response.text
        imported_project_id = response.json()["project"]["id"]
    approval = await db_session.scalar(
        select(TaskApproval)
        .join(Task, Task.id == TaskApproval.task_id)
        .where(Task.project_id == imported_project_id)
    )
    assert approval is not None
    assert (approval.state, approval.policy, approval.decision_note) == ("pending", "all", None)
    approver = await db_session.scalar(
        select(TaskApprovalApprover).where(TaskApprovalApprover.approval_id == approval.id)
    )
    assert approver is not None and approver.user_id == env["member"].id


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

        oversized = b"{" + b" " * import_service.MAX_IMPORT_BYTES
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


async def test_import_preserves_milestones_and_dependency_policy(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        seeded = await _seed_content(client, env)
        parent = seeded["parent"]
        patched = await client.patch(
            f"/api/v1/tasks/{parent['id']}",
            json={
                "is_milestone": True,
                "due_date": "2026-12-31",
                "version": parent["version"],
            },
        )
        assert patched.status_code == 200, patched.text
        policy = await client.patch(
            f"/api/v1/projects/{env['project'].id}",
            json={"dependency_enforcement": "block"},
        )
        assert policy.status_code == 200, policy.text
        archive = await _export(client, env["project"].id)
        exported = next(task for task in archive["tasks"] if task["id"] == parent["id"])
        assert exported["is_milestone"] is True
        assert archive["project"]["dependency_enforcement"] == "block"
        response = await _do_import(client, env["workspace"].id, archive)
        assert response.status_code == 200, response.text
        report = response.json()
    assert report["project"]["dependency_enforcement"] == "block"
    imported = await db_session.scalar(
        select(Task).where(Task.project_id == report["project"]["id"], Task.title == "Parent task")
    )
    assert imported is not None
    assert imported.is_milestone is True


async def test_import_preserves_timestamps_and_relation_dedupe(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        seeded = await _seed_content(client, env)
        source_comment = seeded["comment"]
        reply = (
            await client.post(
                f"/api/v1/tasks/{seeded['parent']['id']}/comments",
                json={
                    "body_json": _doc(f"reply mentioning @{env['member'].username}"),
                    "parent_comment_id": source_comment["id"],
                },
            )
        ).json()
        reacted = await client.post(
            f"/api/v1/comments/{source_comment['id']}/reactions", json={"emoji": "thumbsup"}
        )
        assert reacted.status_code == 201, reacted.text
        resolved = await client.post(f"/api/v1/comments/{source_comment['id']}/resolve")
        assert resolved.status_code == 200, resolved.text
        archive = await _export(client, env["project"].id)
        exported = {comment["id"]: comment for comment in archive["comments"]}
        assert exported[source_comment["id"]]["resolved_at"] is not None
        assert exported[source_comment["id"]]["reactions"] == [
            {"user_id": env["owner"].id, "emoji": "thumbsup"}
        ]
        assert exported[reply["id"]]["parent_comment_id"] == source_comment["id"]
        assert exported[reply["id"]]["mentioned_user_ids"] == [env["member"].id]
        # Both directions of the one stored relation are exported.
        parent_task = next(t for t in archive["tasks"] if t["id"] == seeded["parent"]["id"])
        other_task = next(t for t in archive["tasks"] if t["id"] == seeded["other"]["id"])
        assert [relation["direction"] for relation in parent_task["relations"]] == ["blocks"]
        assert [relation["direction"] for relation in other_task["relations"]] == ["blocked_by"]
        response = await _do_import(client, env["workspace"].id, archive)
        report = response.json()
        assert report["counts"]["relations"] == 1
    project_id = report["project"]["id"]
    imported_task_id = await db_session.scalar(
        select(Task.id).where(Task.project_id == project_id, Task.title == "Parent task")
    )
    imported_comments = (
        await db_session.scalars(
            select(Comment).where(Comment.task_id == imported_task_id).order_by(Comment.id)
        )
    ).all()
    assert [comment.body_text.split(" ")[0] for comment in imported_comments] == ["a", "reply"]
    imported_comment, imported_reply = imported_comments
    assert imported_comment.created_at == datetime.fromisoformat(source_comment["created_at"])
    assert imported_comment.resolved_at is not None
    assert imported_comment.resolved_by_id == env["owner"].id
    assert imported_reply.parent_comment_id == imported_comment.id
    imported_reactions = (
        await db_session.scalars(
            select(CommentReaction).where(CommentReaction.comment_id == imported_comment.id)
        )
    ).all()
    assert [(row.user_id, row.emoji) for row in imported_reactions] == [
        (env["owner"].id, "thumbsup")
    ]
    imported_mentions = (
        await db_session.scalars(
            select(CommentMention).where(CommentMention.comment_id == imported_reply.id)
        )
    ).all()
    assert [row.user_id for row in imported_mentions] == [env["member"].id]


# --- review fixes: relations, duplicates, bounds and caps -----------------------


def _task_with_attachment(archive: dict) -> dict:
    return next(task for task in archive["tasks"] if task["attachments"])


async def test_blocks_relation_is_stored_blocker_to_blocked_in_both_orders(
    authed_client, db_session
) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        await _seed_content(client, env)
        archive = await _export(client, env["project"].id)
        blocked = next(task for task in archive["tasks"] if task["title"] == "Other task")
        blocker = next(task for task in archive["tasks"] if task["title"] == "Parent task")
        # Only the inverse direction survives, and the blocked task is planned
        # first: the stored row must still be blocker -> blocked.
        blocker["relations"] = [
            relation for relation in blocker["relations"] if relation["direction"] != "blocks"
        ]
        archive["tasks"] = [blocked, blocker] + [
            task for task in archive["tasks"] if task not in (blocked, blocker)
        ]
        response = await _do_import(client, env["workspace"].id, archive)
        assert response.status_code == 200, response.text
        project_id = response.json()["project"]["id"]
    tasks = {
        task.title: task
        for task in (
            await db_session.scalars(select(Task).where(Task.project_id == project_id))
        ).all()
    }
    relations = (
        await db_session.scalars(
            select(TaskRelation).where(
                TaskRelation.task_id.in_([task.id for task in tasks.values()])
            )
        )
    ).all()
    assert [(row.task_id, row.related_task_id) for row in relations] == [
        (tasks["Parent task"].id, tasks["Other task"].id)
    ]


async def test_mutual_blocks_relations_import_without_conflict(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        await _seed_content(client, env)
        archive = await _export(client, env["project"].id)
        blocked = next(task for task in archive["tasks"] if task["title"] == "Other task")
        blocker = next(task for task in archive["tasks"] if task["title"] == "Parent task")
        blocker["relations"].append(
            {
                "id": 900_001,
                "direction": "blocked_by",
                "other_task_id": blocked["id"],
                "other_key": blocked["key"],
                "other_title": blocked["title"],
            }
        )
        blocked["relations"].append(
            {
                "id": 900_002,
                "direction": "blocks",
                "other_task_id": blocker["id"],
                "other_key": blocker["key"],
                "other_title": blocker["title"],
            }
        )
        response = await _do_import(client, env["workspace"].id, archive)
        assert response.status_code == 200, response.text
        report = response.json()
        project_id = report["project"]["id"]
    assert "relation_cycle_skipped" in [warning["code"] for warning in report["warnings"]]
    tasks = {
        task.title: task
        for task in (
            await db_session.scalars(select(Task).where(Task.project_id == project_id))
        ).all()
    }
    relations = (
        await db_session.scalars(
            select(TaskRelation).where(
                TaskRelation.task_id.in_([task.id for task in tasks.values()])
            )
        )
    ).all()
    # One direction survives: the reverse edge would close a live cycle.
    assert {(row.task_id, row.related_task_id) for row in relations} == {
        (tasks["Parent task"].id, tasks["Other task"].id),
    }


async def test_duplicate_status_and_board_ids_are_rejected(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        await _seed_content(client, env)
        archive = await _export(client, env["project"].id)
        archive["statuses"].append({**archive["statuses"][0], "name": "Duplicate status"})
        archive["boards"].append({**archive["boards"][0], "name": "Duplicate board"})
        preview = await _do_import(client, env["workspace"].id, archive, dry_run=True)
        assert preview.status_code == 200, preview.text
        report = preview.json()
        assert report["valid"] is False
        codes = {error["code"] for error in report["errors"]}
        assert {"duplicate_status_id", "duplicate_board_id"} <= codes
        real = await _do_import(client, env["workspace"].id, archive)
        assert real.status_code == 422, real.text


async def test_deeply_nested_editor_json_is_a_422_not_a_500(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        await _seed_content(client, env)
        archive = await _export(client, env["project"].id)
        node: dict = {"type": "text", "text": "deep"}
        for _ in range(import_service.MAX_ARCHIVE_DEPTH + 50):
            node = {"type": "paragraph", "children": [node]}
        archive["tasks"][0]["description_json"] = {"root": {"type": "root", "children": [node]}}
        response = await _do_import(client, env["workspace"].id, archive)
        assert response.status_code == 422, response.text
        assert response.json()["code"] == "import_invalid"


def _set_attachment_size(archive: dict, value: int) -> None:
    _task_with_attachment(archive)["attachments"][0]["size_bytes"] = value


_INTEGER_CASES = [
    (
        "task_number",
        lambda archive: archive["tasks"][0].__setitem__("task_number", 2**40),
        "invalid_task_number",
    ),
    (
        "estimate",
        lambda archive: archive["tasks"][0].__setitem__("estimate", 2**40),
        "invalid_task_estimate",
    ),
    (
        "version",
        lambda archive: archive["tasks"][0].__setitem__("version", 2**40),
        "invalid_task_version",
    ),
    (
        "wip_limit",
        lambda archive: archive["statuses"][0].__setitem__("wip_limit", 2**40),
        "invalid_status_wip_limit",
    ),
    ("size_bytes", lambda archive: _set_attachment_size(archive, 2**70), "invalid_attachment_size"),
]


@pytest.mark.parametrize(
    ("_label", "mutate", "code"),
    _INTEGER_CASES,
    ids=[case[0] for case in _INTEGER_CASES],
)
async def test_out_of_range_integers_are_plan_errors(
    authed_client, db_session, _label, mutate, code
) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        await _seed_content(client, env)
        archive = await _export(client, env["project"].id)
        mutate(archive)
        before = await _project_count(db_session)
        preview = await _do_import(client, env["workspace"].id, archive, dry_run=True)
        assert preview.status_code == 200, preview.text
        report = preview.json()
        assert report["valid"] is False
        assert code in {error["code"] for error in report["errors"]}
        real = await _do_import(client, env["workspace"].id, archive)
        assert real.status_code == 422, real.text
        assert await _project_count(db_session) == before


_UNSTORABLE_CASES = [
    ("nan", lambda archive: archive["tasks"][0].update(custom_fields={"x": float("nan")})),
    ("infinity", lambda archive: archive["tasks"][0].update(custom_fields={"x": float("inf")})),
    ("nul", lambda archive: archive["tasks"][0].update(title=f"bad{chr(0)}title")),
    ("surrogate", lambda archive: archive["tasks"][0].update(title=f"bad{chr(0xD800)}title")),
]


@pytest.mark.parametrize(
    ("_label", "mutate"),
    _UNSTORABLE_CASES,
    ids=[case[0] for case in _UNSTORABLE_CASES],
)
async def test_unstorable_json_values_are_rejected_before_insert(
    authed_client, db_session, _label, mutate
) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        await _seed_content(client, env)
        archive = await _export(client, env["project"].id)
        mutate(archive)
        before = await _project_count(db_session)
        response = await _do_import(client, env["workspace"].id, archive)
        assert response.status_code == 422, response.text
        assert response.json()["code"] in {"import_invalid_json", "import_invalid"}
        assert await _project_count(db_session) == before


def _raw_number_archive(archive: dict, token: str) -> tuple[bytes, str]:
    """Serialise the archive with one raw JSON number token spliced in.

    json.dumps cannot emit 1e999 as a float (it becomes Infinity), so the token
    is inserted as text to exercise Python's json exponent-overflow parsing.
    """
    tampered = copy.deepcopy(archive)
    task = tampered["tasks"][0]
    task["custom_fields"] = {"nested": {"deep": ["__NUMBER__"]}}
    return json.dumps(tampered).replace('"__NUMBER__"', token).encode(), task["title"]


_NON_FINITE_NUMBER_CASES = [
    ("1e999", "import_invalid"),
    ("-1e999", "import_invalid"),
    ("1e309", "import_invalid"),
    ("-1e309", "import_invalid"),
    ("NaN", "import_invalid_json"),
    ("Infinity", "import_invalid_json"),
    ("-Infinity", "import_invalid_json"),
    ("1e", "import_invalid_json"),
]


@pytest.mark.parametrize(
    ("token", "code"),
    _NON_FINITE_NUMBER_CASES,
    ids=[case[0] for case in _NON_FINITE_NUMBER_CASES],
)
async def test_non_finite_json_numbers_are_rejected_in_dry_run_and_import(
    authed_client, db_session, token, code
) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        await _seed_content(client, env)
        archive = await _export(client, env["project"].id)
        content, _title = _raw_number_archive(archive, token)
        before = await _project_count(db_session)
        for dry_run in (True, False):
            response = await _do_import(client, env["workspace"].id, content, dry_run=dry_run)
            assert response.status_code == 422, response.text
            assert response.json()["code"] == code
        assert await _project_count(db_session) == before


_FINITE_NUMBER_TOKENS = [
    "1e308",
    "-1e308",
    "1.7976931348623157e308",
    "5e-324",
    "0.0",
    "-0.0",
]


@pytest.mark.parametrize("token", _FINITE_NUMBER_TOKENS)
async def test_finite_boundary_json_numbers_round_trip(authed_client, db_session, token) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        await _seed_content(client, env)
        archive = await _export(client, env["project"].id)
        content, title = _raw_number_archive(archive, token)
        preview = await _do_import(client, env["workspace"].id, content, dry_run=True)
        assert preview.status_code == 200, preview.text
        assert preview.json()["valid"] is True
        imported = await _do_import(client, env["workspace"].id, content)
        assert imported.status_code == 200, imported.text
        result = imported.json()
        assert result["valid"] is True
        task = await db_session.scalar(
            select(Task).where(Task.project_id == result["project"]["id"], Task.title == title)
        )
        assert task is not None
        # JSONB normalises numbers to numeric, so an integral value comes back
        # as int; compare the float it represents with the parsed token.
        stored = task.custom_fields["nested"]["deep"][0]
        assert float(stored) == float(token)


async def test_item_caps_count_distinct_tags_not_references(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        await _seed_content(client, env)
        archive = await _export(client, env["project"].id)
    payload = import_service.ProjectImportFile.model_validate(archive)
    tagged = next(task for task in payload.tasks if task.tags)
    payload.tasks = [
        tagged.model_copy(update={"id": index + 1, "task_number": index + 1})
        for index in range(import_service.MAX_TAGS + 1_000)
    ]
    assert import_service._check_item_caps(import_service.ImportPlan(payload=payload)) is True
    payload.tasks = [
        tagged.model_copy(
            update={
                "id": index + 1,
                "task_number": index + 1,
                "tags": [tagged.tags[0].model_copy(update={"id": 100_000 + index})],
            }
        )
        for index in range(import_service.MAX_TAGS + 1)
    ]
    plan = import_service.ImportPlan(payload=payload)
    assert import_service._check_item_caps(plan) is False
    assert "import_too_large" in {error.code for error in plan.errors}


async def test_attachment_task_and_per_task_limit_are_validated(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        await _seed_content(client, env)
        archive = await _export(client, env["project"].id)
        owner = _task_with_attachment(archive)
        other = next(task for task in archive["tasks"] if task["id"] != owner["id"])

        mismatched = copy.deepcopy(archive)
        _task_with_attachment(mismatched)["attachments"][0]["task_id"] = other["id"]
        preview = await _do_import(client, env["workspace"].id, mismatched, dry_run=True)
        assert preview.status_code == 200, preview.text
        assert "attachment_task_mismatch" in {error["code"] for error in preview.json()["errors"]}

        crowded = copy.deepcopy(archive)
        target = _task_with_attachment(crowded)
        template = target["attachments"][0]
        target["attachments"] = [
            {**template, "id": 500_000 + index, "comment_id": None}
            for index in range(import_service.MAX_ATTACHMENTS_PER_TASK + 1)
        ]
        preview = await _do_import(client, env["workspace"].id, crowded, dry_run=True)
        assert preview.status_code == 200, preview.text
        assert "attachment_limit" in {error["code"] for error in preview.json()["errors"]}


async def test_boardless_task_is_repaired_to_the_default_board(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        await _seed_content(client, env)
        archive = await _export(client, env["project"].id)
        archive["tasks"][0]["board_id"] = None
        response = await _do_import(client, env["workspace"].id, archive)
        assert response.status_code == 200, response.text
        report = response.json()
        assert "board_missing_repaired" in {warning["code"] for warning in report["warnings"]}
        project_id = report["project"]["id"]
    board = await db_session.scalar(select(Board).where(Board.project_id == project_id))
    assert board is not None
    tasks = (await db_session.scalars(select(Task).where(Task.project_id == project_id))).all()
    assert all(task.board_id == board.id for task in tasks)


async def test_names_and_titles_are_trimmed_before_validation_and_storage(
    authed_client, db_session
) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        await _seed_content(client, env)
        archive = await _export(client, env["project"].id)
        archive["statuses"][0]["name"] = f"  {archive['statuses'][0]['name']}  "
        archive["boards"][0]["name"] = f"  {archive['boards'][0]['name']}  "
        archive["tasks"][0]["title"] = f"  {archive['tasks'][0]['title']}  "
        response = await _do_import(client, env["workspace"].id, archive)
        assert response.status_code == 200, response.text
        project_id = response.json()["project"]["id"]
    status = await db_session.scalar(
        select(TaskStatus).where(TaskStatus.project_id == project_id, TaskStatus.name == "Todo")
    )
    assert status is not None
    board = await db_session.scalar(select(Board).where(Board.project_id == project_id))
    assert board is not None and board.name == "Board"
    titles = (
        await db_session.scalars(select(Task.title).where(Task.project_id == project_id))
    ).all()
    assert all(title == title.strip() for title in titles)


async def test_pydantic_error_list_is_bounded(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        archive = await _export(client, env["project"].id)
        archive["tasks"] = [{"id": index} for index in range(300)]
        response = await _do_import(client, env["workspace"].id, archive)
        assert response.status_code == 422, response.text
        problem = response.json()
        assert problem["code"] == "import_invalid"
        assert len(problem["errors"]) <= import_service.MAX_ERRORS + 1
        assert any("omitted" in error["detail"] for error in problem["errors"])


async def test_newer_major_archive_with_changed_shape_keeps_the_version_code(
    authed_client, db_session
) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        archive = await _export(client, env["project"].id)
        archive["format_version"] = "2.0.0"
        archive["tasks"] = [{"id": 1}]
        response = await _do_import(client, env["workspace"].id, archive)
        assert response.status_code == 422, response.text
        assert response.json()["code"] == "format_version_unsupported"


async def test_format_version_invalid_and_missing_statuses_are_reported(
    authed_client, db_session
) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        archive = await _export(client, env["project"].id)
        invalid = await _do_import(
            client, env["workspace"].id, dict(archive, format_version="banana"), dry_run=True
        )
        assert invalid.status_code == 200, invalid.text
        assert "format_version_invalid" in {error["code"] for error in invalid.json()["errors"]}
        no_statuses = await _do_import(
            client, env["workspace"].id, dict(archive, statuses=[]), dry_run=True
        )
        assert no_statuses.status_code == 200, no_statuses.text
        assert "missing_statuses" in {error["code"] for error in no_statuses.json()["errors"]}


async def test_project_imported_activity_is_published_after_commit(
    authed_client, db_session, monkeypatch
) -> None:
    env = await _env(db_session)
    published: list = []

    async def record(_db, row):
        published.append(row)

    monkeypatch.setattr(import_service, "publish_activity_row", record)
    async with authed_client(env["owner"]) as client:
        await _seed_content(client, env)
        archive = await _export(client, env["project"].id)
        response = await _do_import(client, env["workspace"].id, archive)
        assert response.status_code == 200, response.text
        project_id = response.json()["project"]["id"]
    assert [row.verb for row in published] == ["project.imported"]
    assert published[0].project_id == project_id
    assert await db_session.get(Project, project_id) is not None


async def test_import_normalizes_a_milestone_without_a_due_date(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        await _seed_content(client, env)
        archive = await _export(client, env["project"].id)
        source = archive["tasks"][0]
        source["is_milestone"] = True
        source["due_date"] = None
        response = await _do_import(client, env["workspace"].id, archive)
        assert response.status_code == 200, response.text
        report = response.json()
    assert "milestone_due_date_missing" in [warning["code"] for warning in report["warnings"]]
    imported = await db_session.scalar(
        select(Task).where(
            Task.project_id == report["project"]["id"], Task.title == source["title"]
        )
    )
    assert imported is not None
    assert imported.is_milestone is False


async def test_import_skips_cyclic_dependency_edges(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        seeded = await _seed_content(client, env)
        archive = await _export(client, env["project"].id)
        parent = next(task for task in archive["tasks"] if task["id"] == seeded["parent"]["id"])
        other = next(task for task in archive["tasks"] if task["id"] == seeded["other"]["id"])
        # The seeded relation is parent -> other; adding the reverse closes a
        # cycle that pre-EAB-94 archives could legitimately contain.
        other["relations"].append(
            {
                "id": 9999,
                "direction": "blocks",
                "other_task_id": parent["id"],
                "other_key": parent["key"],
                "other_title": parent["title"],
            }
        )
        response = await _do_import(client, env["workspace"].id, archive)
        assert response.status_code == 200, response.text
        report = response.json()
    assert "relation_cycle_skipped" in [warning["code"] for warning in report["warnings"]]
    assert report["counts"]["relations"] == 1
