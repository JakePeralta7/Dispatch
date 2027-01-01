"""CSV/external-source import through the API (shares the archive pipeline)."""

from __future__ import annotations

import json

from sqlalchemy import func, select

from app.models import Project, Tag, Task
from tests.api_helpers import (
    add_project_member,
    add_workspace_member,
    create_seeded_project,
    create_user,
    create_workspace,
)

IMPORT_PATH = "/api/v1/projects/import"

_ASANA_CSV = (
    "Task ID,Name,Section/Column,Assignee,Assignee Email,Notes,Due Date,Tags,Completed At\n"
    "1,Write docs,Doing,alice,alice@example.com,First body,2026-02-01,infra,\n"
    "2,Ship docs,Done,bob,,Second body,2026-02-02,docs,2026-01-03\n"
)


async def _env(db_session):
    # Display names deliberately differ from usernames: the CSV export
    # writes both and the importer must prefer the stable username.
    owner = await create_user(db_session, "csv-owner", display_name="CSV Owner")
    viewer = await create_user(db_session, "csv-viewer", display_name="CSV Viewer")
    outsider = await create_user(db_session, "csv-outsider", display_name="CSV Outsider")
    workspace = await create_workspace(db_session, name="CSV Workspace")
    for user, role in ((owner, "owner"), (viewer, "viewer")):
        await add_workspace_member(db_session, workspace, user, role)
    return {"owner": owner, "viewer": viewer, "outsider": outsider, "workspace": workspace}


async def _import(
    client,
    workspace_id: int,
    content: str | bytes,
    *,
    source: str = "csv",
    filename: str = "export.csv",
    dry_run: bool = False,
    column_map: dict | None = None,
    project_name: str | None = None,
    user_map: dict | None = None,
):
    data = {
        "workspace_id": str(workspace_id),
        "dry_run": "true" if dry_run else "false",
        "source": source,
    }
    if column_map is not None:
        data["column_map"] = json.dumps(column_map)
    if project_name is not None:
        data["project_name"] = project_name
    if user_map is not None:
        data["user_map"] = json.dumps(user_map)
    payload = content.encode() if isinstance(content, str) else content
    return await client.post(
        IMPORT_PATH,
        data=data,
        files={"file": (filename, payload, "text/csv")},
    )


async def test_import_sources_endpoint_lists_registry_metadata(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        response = await client.get("/api/v1/import-sources")
    assert response.status_code == 200, response.text
    body = response.json()
    items = body["items"]
    assert [item["id"] for item in items] == [
        "dispatch",
        "csv",
        "asana",
        "monday",
        "trello",
        "jira",
    ]
    assert items[0]["capabilities"] == {
        "supports_column_map": False,
        "supports_project_name": False,
        "supports_header_mapping": False,
        "is_native_archive": True,
    }
    assert items[1]["capabilities"]["supports_column_map"] is True
    assert items[1]["accept"] == ".csv,text/csv"


async def test_import_sources_endpoint_requires_auth(client) -> None:
    response = await client.get("/api/v1/import-sources")
    assert response.status_code == 401, response.text
    assert response.json()["code"] == "unauthorized"


async def test_csv_dry_run_reports_mapping_and_writes_nothing(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        response = await _import(
            client, env["workspace"].id, _ASANA_CSV, source="asana", dry_run=True
        )
        assert response.status_code == 200, response.text
        report = response.json()
        assert report["dry_run"] is True
        assert report["valid"] is True
        assert report["project"] is None
        assert report["source"] == "asana"
        assert report["mapping"]["title"] == "Name"
        assert report["mapping"]["status"] == "Section/Column"
        assert report["counts"]["tasks"] == 2
    assert await db_session.scalar(select(func.count()).select_from(Project)) == 0


async def test_asana_csv_import_creates_project_tasks_statuses_and_comments(
    authed_client, db_session
) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        response = await _import(
            client,
            env["workspace"].id,
            _ASANA_CSV,
            source="asana",
            project_name="Migrated Asana",
            user_map={"alice": env["owner"].username},
        )
        assert response.status_code == 200, response.text
        report = response.json()
        assert report["dry_run"] is False
        assert report["valid"] is True
        project_id = report["project"]["id"]
        assert report["project"]["name"] == "Migrated Asana"
        assert report["source"] == "asana"
    project = await db_session.get(Project, project_id)
    assert project is not None
    tasks = (
        await db_session.scalars(
            select(Task).where(Task.project_id == project_id).order_by(Task.task_number)
        )
    ).all()
    assert [task.title for task in tasks] == ["Write docs", "Ship docs"]
    assert tasks[0].assignee_id == env["owner"].id  # user_map: alice -> csv-owner
    assert tasks[1].status_id != tasks[0].status_id
    tags = (
        await db_session.scalars(select(Tag).where(Tag.workspace_id == env["workspace"].id))
    ).all()
    assert {tag.name for tag in tags} == {"infra", "docs"}


async def test_row_errors_carry_row_numbers_and_block_the_real_import(
    authed_client, db_session
) -> None:
    env = await _env(db_session)
    broken = "Title,Status\nGood,Todo\n,Todo\n"
    async with authed_client(env["owner"]) as client:
        preview = await _import(client, env["workspace"].id, broken, dry_run=True)
        assert preview.status_code == 200, preview.text
        report = preview.json()
        assert report["valid"] is False
        assert [(error["code"], error["row"]) for error in report["errors"]] == [
            ("row_missing_title", 3)
        ]
        real = await _import(client, env["workspace"].id, broken)
        assert real.status_code == 422, real.text
        assert real.json()["code"] == "import_invalid"
    assert await db_session.scalar(select(func.count()).select_from(Project)) == 0


async def test_explicit_column_map_and_invalid_map(authed_client, db_session) -> None:
    env = await _env(db_session)
    body = "Task,State,My Column\nHello,Doing,x\n"
    async with authed_client(env["owner"]) as client:
        response = await _import(
            client,
            env["workspace"].id,
            body,
            column_map={
                "title": "Task",
                "status": "State",
                "custom_fields": {"My Column": "my_field"},
            },
            dry_run=True,
        )
        assert response.status_code == 200, response.text
        assert response.json()["mapping"]["custom_fields.my_field"] == "My Column"
        bad = await _import(
            client, env["workspace"].id, body, column_map={"title": "Missing"}, dry_run=True
        )
        assert bad.status_code == 422, bad.text
        unknown = await _import(
            client, env["workspace"].id, body, column_map={"nope": "Task"}, dry_run=True
        )
        assert unknown.status_code == 422, unknown.text


async def test_auto_source_and_archive_only_options(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        detected = await _import(
            client, env["workspace"].id, "Title,Status\nAuto,Todo\n", source="auto", dry_run=True
        )
        assert detected.status_code == 200, detected.text
        assert detected.json()["source"] == "csv"
        rejected = await _import(
            client,
            env["workspace"].id,
            b'{"format_version": "1.0.0"}',
            source="dispatch",
            column_map={"title": "Title"},
        )
        assert rejected.status_code == 422, rejected.text
        assert rejected.json()["code"] == "import_invalid_source_options"


async def test_csv_import_authorization_matrix(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["viewer"]) as viewer:
        denied = await _import(viewer, env["workspace"].id, _ASANA_CSV, source="asana")
        assert denied.status_code == 403, denied.text
    async with authed_client(env["outsider"]) as outsider:
        invisible = await _import(outsider, env["workspace"].id, _ASANA_CSV, source="asana")
        assert invisible.status_code == 404, invisible.text


async def test_dispatch_csv_export_round_trips_through_csv_import(
    authed_client, db_session
) -> None:
    env = await _env(db_session)
    project, _board, todo, doing, _done = await create_seeded_project(
        db_session, env["workspace"], name="Round Trip", key_prefix="RT"
    )
    await add_project_member(db_session, project, env["owner"], "owner")
    async with authed_client(env["owner"]) as client:
        parent = (
            await client.post(
                f"/api/v1/projects/{project.id}/tasks",
                json={"title": "Parent", "assignee_id": env["owner"].id, "priority": "high"},
            )
        ).json()
        child = (
            await client.post(
                f"/api/v1/projects/{project.id}/tasks",
                json={"title": "Child", "parent_task_id": parent["id"]},
            )
        ).json()
        assert child["parent_task_id"] == parent["id"]
        moved = await client.post(
            f"/api/v1/tasks/{parent['id']}/move",
            json={"status_id": doing.id, "version": parent["version"]},
        )
        assert moved.status_code == 200, moved.text
        exported = await client.get(
            f"/api/v1/projects/{project.id}/export", params={"format": "csv"}
        )
        assert exported.status_code == 200, exported.text
        response = await _import(
            client,
            env["workspace"].id,
            exported.text.encode(),
            project_name="Round Trip Import",
        )
        assert response.status_code == 200, response.text
        report = response.json()
        assert report["valid"] is True
        assert report["counts"]["tasks"] == 1
        assert report["counts"]["subtasks"] == 1
        new_project_id = report["project"]["id"]
    tasks = (
        await db_session.scalars(
            select(Task).where(Task.project_id == new_project_id).order_by(Task.task_number)
        )
    ).all()
    # CSV rows follow status order, so task numbers need not follow source order;
    # parent_key is what reconnects the subtask.
    by_title = {task.title: task for task in tasks}
    assert set(by_title) == {"Parent", "Child"}
    assert by_title["Parent"].priority == "high"
    assert by_title["Parent"].assignee_id == env["owner"].id
    assert by_title["Child"].parent_task_id == by_title["Parent"].id
    assert by_title["Parent"].status_id != by_title["Child"].status_id
