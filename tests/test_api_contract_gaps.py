"""Contract tests for public API operations that had no exercising test in the map."""

from __future__ import annotations

from datetime import UTC, datetime

from app.auth.sessions import create_session
from app.models import EmailOutbox
from tests.api_helpers import (
    add_project_member,
    add_workspace_member,
    create_seeded_project,
    create_user,
    create_workspace,
)


async def test_admin_retry_email_outbox_requeues_dead_letter(authed_client, db_session) -> None:
    """Behavior: instance admin retry requeues a dead-letter email outbox row.

    Failure: retry leaves stale status/attempts or fails to expose the requeued row.
    """
    admin = await create_user(db_session, "admin-outbox-retry", is_instance_admin=True)
    row = EmailOutbox(
        to_address="recipient@example.test",
        subject="Retry me",
        body_text="body",
        template_key="test_email",
        template_version=1,
        status="dead_letter",
        attempts=3,
        max_attempts=3,
        next_attempt_at=datetime.now(UTC),
        last_error="smtp failed",
    )
    db_session.add(row)
    await db_session.commit()
    async with authed_client(admin) as client:
        response = await client.post(f"/api/v1/admin/email/outbox/{row.id}/retry")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "pending"
    assert body["attempts"] == 0
    assert body["last_error"] is None


async def test_admin_revoke_single_session(authed_client, db_session) -> None:
    """Behavior: instance admin can delete one live session of another user.

    Failure: the admin session-revoke route leaves the row live or returns the wrong status.
    """
    admin = await create_user(db_session, "admin-session-revoke", is_instance_admin=True)
    target = await create_user(db_session, "target-session-revoke")
    session, _raw = await create_session(db_session, target)
    await db_session.commit()
    async with authed_client(admin) as client:
        response = await client.delete(f"/api/v1/admin/users/{target.id}/sessions/{session.id}")
        listed = await client.get(f"/api/v1/admin/users/{target.id}/sessions")
    assert response.status_code == 204
    assert listed.status_code == 200, listed.text
    assert all(item["id"] != session.id for item in listed.json()["items"])


async def test_workspace_rule_get_update_delete(authed_client, db_session) -> None:
    """Behavior: workspace-scoped automation rules support read, patch and delete.

    Failure: workspace rule routes reject valid admin operations or return stale/deleted rows.
    """
    admin = await create_user(db_session, "workspace-rule-admin")
    workspace = await create_workspace(db_session, name="Workspace Rules")
    await add_workspace_member(db_session, workspace, admin, "admin")
    payload = {
        "name": "Workspace rule",
        "trigger": "task.created",
        "trigger_config": {},
        "conditions": {"match": "all", "items": []},
        "actions": [{"type": "set_priority", "priority": "high"}],
    }
    async with authed_client(admin) as client:
        created = await client.post(
            f"/api/v1/workspaces/{workspace.id}/automation-rules", json=payload
        )
        assert created.status_code == 201, created.text
        rule_id = created.json()["id"]
        listed = await client.get(f"/api/v1/workspaces/{workspace.id}/automation-rules")
        assert listed.status_code == 200, listed.text
        assert any(item["id"] == rule_id for item in listed.json()["items"])
        fetched = await client.get(f"/api/v1/workspaces/{workspace.id}/automation-rules/{rule_id}")
        assert fetched.status_code == 200, fetched.text
        assert fetched.json()["name"] == "Workspace rule"
        updated = await client.patch(
            f"/api/v1/workspaces/{workspace.id}/automation-rules/{rule_id}",
            json={"name": "Renamed rule", "version": 1},
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["name"] == "Renamed rule"
        deleted = await client.delete(
            f"/api/v1/workspaces/{workspace.id}/automation-rules/{rule_id}?version=2"
        )
        assert deleted.status_code == 204
        missing = await client.get(f"/api/v1/workspaces/{workspace.id}/automation-rules/{rule_id}")
        assert missing.status_code == 404


async def test_unlink_goal_project_removes_the_link(authed_client, db_session) -> None:
    """Behavior: deleting a goal-project link removes it from the goal rollup.

    Failure: the DELETE link route leaves the project linked or returns the wrong status.
    """
    owner = await create_user(db_session, "goal-unlink-owner")
    workspace = await create_workspace(db_session, name="Goal Unlink")
    await add_workspace_member(db_session, workspace, owner, "admin")
    project, _board, _todo, _doing, _done = await create_seeded_project(
        db_session, workspace, name="Goal Unlink Project", key_prefix="GUP"
    )
    await add_project_member(db_session, project, owner, "admin")
    async with authed_client(owner) as client:
        created = await client.post(
            f"/api/v1/workspaces/{workspace.id}/goals", json={"title": "Unlink goal"}
        )
        assert created.status_code == 201, created.text
        goal_id = created.json()["id"]
        linked = await client.put(f"/api/v1/goals/{goal_id}/projects/{project.id}")
        assert linked.status_code == 200, linked.text
        unlinked = await client.delete(f"/api/v1/goals/{goal_id}/projects/{project.id}")
        assert unlinked.status_code == 204
        detail = await client.get(f"/api/v1/goals/{goal_id}")
        assert detail.status_code == 200, detail.text
        assert all(row["id"] != project.id for row in detail.json()["linked_projects"])


async def test_delete_project_template_removes_snapshot(authed_client, db_session) -> None:
    """Behavior: deleting a project template removes it from the workspace library.

    Failure: DELETE leaves the template readable or returns a non-204 status.
    """
    owner = await create_user(db_session, "template-delete-owner")
    workspace = await create_workspace(db_session, name="Template Delete")
    await add_workspace_member(db_session, workspace, owner, "admin")
    project, _board, _todo, _doing, _done = await create_seeded_project(
        db_session, workspace, name="Template Source", key_prefix="TDS"
    )
    await add_project_member(db_session, project, owner, "admin")
    async with authed_client(owner) as client:
        created = await client.post(
            f"/api/v1/workspaces/{workspace.id}/project-templates",
            json={"project_id": project.id, "name": "Delete me"},
        )
        assert created.status_code == 201, created.text
        template_id = created.json()["id"]
        deleted = await client.delete(
            f"/api/v1/workspaces/{workspace.id}/project-templates/{template_id}"
        )
        missing = await client.get(
            f"/api/v1/workspaces/{workspace.id}/project-templates/{template_id}"
        )
    assert deleted.status_code == 204
    assert missing.status_code == 404
