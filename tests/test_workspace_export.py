"""Workspace/instance NDJSON export: records, counts, visibility and round trip."""

from __future__ import annotations

import json

from app.models import ProjectTemplate, TaskTemplate
from tests.api_helpers import (
    add_project_member,
    add_workspace_member,
    create_seeded_project,
    create_user,
    create_workspace,
)


def _records(text: str) -> list[dict]:
    return [json.loads(line) for line in text.splitlines() if line.strip()]


async def _env(db_session):
    admin = await create_user(db_session, "export-admin", display_name="export-admin")
    member = await create_user(db_session, "export-member", display_name="export-member")
    outsider = await create_user(db_session, "export-outsider", display_name="export-outsider")
    instance_admin = await create_user(
        db_session, "export-super", display_name="export-super", is_instance_admin=True
    )
    workspace = await create_workspace(db_session, name="Export Workspace")
    for user, role in ((admin, "admin"), (member, "member")):
        await add_workspace_member(db_session, workspace, user, role)
    project, _board, todo, _doing, _done = await create_seeded_project(
        db_session, workspace, name="Exported Project", key_prefix="EXP"
    )
    await add_project_member(db_session, project, admin, "admin")
    return {
        "admin": admin,
        "member": member,
        "outsider": outsider,
        "instance_admin": instance_admin,
        "workspace": workspace,
        "project": project,
        "todo": todo,
    }


async def test_workspace_export_streams_workspace_projects_activity_and_footer(
    authed_client, db_session
) -> None:
    env = await _env(db_session)
    async with authed_client(env["admin"]) as client:
        task = (
            await client.post(
                f"/api/v1/projects/{env['project'].id}/tasks",
                json={"title": "Exported task"},
            )
        ).json()
        comment = await client.post(
            f"/api/v1/tasks/{task['id']}/comments",
            json={
                "body_json": {
                    "root": {
                        "type": "root",
                        "children": [
                            {
                                "type": "paragraph",
                                "children": [{"type": "text", "text": "hello"}],
                            }
                        ],
                    }
                }
            },
        )
        assert comment.status_code == 201, comment.text
        response = await client.get(f"/api/v1/workspaces/{env['workspace'].id}/export")
        assert response.status_code == 200, response.text
        assert response.headers["content-type"].startswith("application/x-ndjson")
        assert "workspace-export.ndjson" in response.headers["content-disposition"]
        records = _records(response.text)

    kinds = [record["type"] for record in records]
    assert kinds[0] == "header"
    assert records[0]["kind"] == "workspace"
    assert records[0]["format_version"] == "1.1.0"
    assert kinds[-1] == "footer"
    workspace_record = next(record for record in records if record["type"] == "workspace")
    assert workspace_record["workspace"]["id"] == env["workspace"].id
    assert {member["username"] for member in workspace_record["members"]} == {
        "export-admin",
        "export-member",
    }
    project_record = next(record for record in records if record["type"] == "project")
    archive = project_record["archive"]
    assert archive["format_version"] == "1.1.0"
    assert [item["title"] for item in archive["tasks"]] == ["Exported task"]
    assert archive["comments"][0]["body_text"] == "hello"
    activity = [record for record in records if record["type"] == "activity"]
    assert activity
    assert any(record["verb"].startswith("task.") for record in activity)
    footer = records[-1]
    assert footer["complete"] is True
    assert footer["counts"]["workspaces"] == 1
    assert footer["counts"]["projects"] == 1
    assert footer["counts"]["tasks"] == 1
    assert footer["counts"]["comments"] == 1
    assert footer["counts"]["activity"] == len(activity)


async def test_exported_project_record_reimports_through_the_archive_endpoint(
    authed_client, db_session
) -> None:
    env = await _env(db_session)
    target = await create_workspace(db_session, name="Export Target")
    await add_workspace_member(db_session, target, env["admin"], "owner")
    async with authed_client(env["admin"]) as client:
        await client.post(
            f"/api/v1/projects/{env['project'].id}/tasks",
            json={"title": "Reimport me"},
        )
        response = await client.get(f"/api/v1/workspaces/{env['workspace'].id}/export")
        assert response.status_code == 200, response.text
        project_record = next(
            record for record in _records(response.text) if record["type"] == "project"
        )
        imported = await client.post(
            "/api/v1/projects/import",
            data={"workspace_id": str(target.id), "dry_run": "false"},
            files={
                "file": (
                    "workspace-record.json",
                    json.dumps(project_record["archive"]).encode(),
                    "application/json",
                )
            },
        )
        assert imported.status_code == 200, imported.text
        assert imported.json()["valid"] is True
        assert imported.json()["counts"]["tasks"] == 1


async def test_instance_export_requires_instance_admin_and_streams_every_workspace(
    authed_client, db_session
) -> None:
    env = await _env(db_session)
    async with authed_client(env["admin"]) as client:
        denied = await client.get("/api/v1/export")
        assert denied.status_code == 403, denied.text
    async with authed_client(env["instance_admin"]) as client:
        response = await client.get("/api/v1/export")
        assert response.status_code == 200, response.text
        records = _records(response.text)
    assert records[0]["type"] == "header"
    assert records[0]["kind"] == "instance"
    assert records[-1]["type"] == "footer"
    # Nothing in this test writes activity, and the DB fixture truncates every
    # table, so the counts are exact rather than "at least one".
    assert records[-1]["counts"] == {
        "workspaces": 1,
        "projects": 1,
        "tasks": 0,
        "comments": 0,
        "attachments": 0,
        "time_entries": 0,
        "activity": 0,
        "project_templates": 0,
        "task_templates": 0,
    }
    assert any(record["type"] == "workspace" for record in records)
    assert any(record["type"] == "project" for record in records)


async def test_workspace_export_does_not_leak_another_workspace(authed_client, db_session) -> None:
    env = await _env(db_session)
    other_workspace = await create_workspace(db_session, name="Other Workspace")
    await add_workspace_member(db_session, other_workspace, env["admin"], "admin")
    other_project, _board, _todo, _doing, _done = await create_seeded_project(
        db_session, other_workspace, name="Other Project", key_prefix="OTH"
    )
    async with authed_client(env["admin"]) as client:
        created = await client.post(
            f"/api/v1/projects/{other_project.id}/tasks", json={"title": "Other task"}
        )
        assert created.status_code == 201, created.text
        response = await client.get(f"/api/v1/workspaces/{env['workspace'].id}/export")
        assert response.status_code == 200, response.text
        records = _records(response.text)
    assert "Other task" not in response.text
    project_records = [record for record in records if record["type"] == "project"]
    assert [record["workspace_id"] for record in project_records] == [env["workspace"].id]
    activity = [record for record in records if record["type"] == "activity"]
    assert all(record["workspace_id"] == env["workspace"].id for record in activity)


async def test_workspace_export_visibility_matrix(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["member"]) as member:
        denied = await member.get(f"/api/v1/workspaces/{env['workspace'].id}/export")
        assert denied.status_code == 403, denied.text
    async with authed_client(env["outsider"]) as outsider:
        invisible = await outsider.get(f"/api/v1/workspaces/{env['workspace'].id}/export")
        assert invisible.status_code == 404, invisible.text
        missing = await outsider.get("/api/v1/workspaces/999999/export")
        assert missing.status_code == 404, missing.text


async def test_workspace_export_includes_template_libraries(authed_client, db_session) -> None:
    env = await _env(db_session)
    db_session.add(
        ProjectTemplate(
            workspace_id=env["workspace"].id,
            source_project_id=env["project"].id,
            name="Exported template",
            description=None,
            snapshot={
                "format_version": "1.0.0",
                "statuses": [],
                "boards": [],
                "tasks": [],
                "relations": [],
            },
        )
    )
    db_session.add(
        TaskTemplate(
            workspace_id=env["workspace"].id,
            name="Exported task template",
            title="Do the thing",
            priority="high",
        )
    )
    await db_session.commit()
    async with authed_client(env["admin"]) as client:
        response = await client.get(f"/api/v1/workspaces/{env['workspace'].id}/export")
        assert response.status_code == 200, response.text
        records = _records(response.text)
    templates = next(record for record in records if record["type"] == "templates")
    assert [row["name"] for row in templates["project_templates"]] == ["Exported template"]
    assert templates["project_templates"][0]["snapshot"]["format_version"] == "1.0.0"
    assert [row["name"] for row in templates["task_templates"]] == ["Exported task template"]
    assert records[-1]["counts"]["project_templates"] == 1
    assert records[-1]["counts"]["task_templates"] == 1
