"""Approvals (EAB-103): transitions, policies, authz, versions, notifications."""

from __future__ import annotations

from sqlalchemy import select

from app.models import (
    ActivityEvent,
    Notification,
    NotificationMute,
    NotificationPreference,
    TaskApproval,
    TaskApprovalApprover,
)
from app.services.webhooks import event_type_for_verb
from tests.api_helpers import (
    add_project_member,
    add_workspace_member,
    create_seeded_project,
    create_user,
    create_workspace,
)


async def _env(db_session, *, name: str = "Approvals", prefix: str = "APR"):
    owner = await create_user(db_session, f"owner-{name.lower()}")
    approver = await create_user(db_session, f"approver-{name.lower()}")
    second = await create_user(db_session, f"second-{name.lower()}")
    member = await create_user(db_session, f"member-{name.lower()}")
    viewer = await create_user(db_session, f"viewer-{name.lower()}")
    outsider = await create_user(db_session, f"outsider-{name.lower()}")
    workspace = await create_workspace(db_session, name=name)
    for user, role in (
        (owner, "owner"),
        (approver, "member"),
        (second, "member"),
        (member, "member"),
        (viewer, "viewer"),
    ):
        await add_workspace_member(db_session, workspace, user, role)
    project, board, todo, doing, done = await create_seeded_project(
        db_session, workspace, name=f"{name} Project", key_prefix=prefix
    )
    for user, role in (
        (owner, "owner"),
        (approver, "member"),
        (second, "member"),
        (member, "member"),
        (viewer, "viewer"),
    ):
        await add_project_member(db_session, project, user, role)
    return {
        "owner": owner,
        "approver": approver,
        "second": second,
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


async def _create(client, env, **fields) -> dict:
    fields.setdefault("title", "Approval task")
    response = await client.post(f"/api/v1/projects/{env['project'].id}/tasks", json=fields)
    assert response.status_code == 201, response.text
    return response.json()


def _request_body(env, *approvers, policy: str = "any", version: int, note: str | None = None):
    body = {
        "approver_ids": [user.id for user in approvers],
        "policy": policy,
        "expected_version": version,
    }
    if note is not None:
        body["note"] = note
    return body


async def test_request_and_approve_keep_status_invariants(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        task = await _create(client, env, status_id=env["todo"].id)
        requested = await client.post(
            f"/api/v1/tasks/{task['id']}/approval/request",
            json=_request_body(
                env, env["approver"], env["second"], version=task["version"], note="Please sign off"
            ),
        )
        assert requested.status_code == 200, requested.text
        body = requested.json()
        assert body["state"] == "pending"
        assert body["version"] == task["version"] + 1
        assert [entry["user"]["id"] for entry in body["approvers"]] == sorted(
            [env["approver"].id, env["second"].id]
        )
        assert body["history"][0]["action"] == "requested"

        listed = await client.get(f"/api/v1/projects/{env['project'].id}/tasks")
        row = next(item for item in listed.json()["items"] if item["id"] == task["id"])
        assert row["approval_state"] == "pending"
        assert row["approval_pending"] is True
        assert set(row["approval_approver_ids"]) == {env["approver"].id, env["second"].id}

        detail = await client.get(f"/api/v1/tasks/{task['id']}")
        assert detail.json()["approval"]["state"] == "pending"

    async with authed_client(env["approver"]) as client:
        decided = await client.post(
            f"/api/v1/tasks/{task['id']}/approval/decide",
            json={"decision": "approved", "note": "LGTM", "expected_version": body["version"]},
        )
        assert decided.status_code == 200, decided.text
        decided_body = decided.json()
        assert decided_body["state"] == "approved"
        assert decided_body["decision_note"] == "LGTM"
        assert decided_body["my_decision"] == "approved"

    async with authed_client(env["owner"]) as client:
        after = await client.get(f"/api/v1/tasks/{task['id']}")
        payload = after.json()
        # Approval records sign-off only: status/completed_at stay owned by
        # the status transition service.
        assert payload["status_id"] == env["todo"].id
        assert payload["completed_at"] is None
        assert payload["approval_state"] == "approved"

        # A decided request can be re-opened; the round increments and the
        # approver votes reset.
        reopened = await client.post(
            f"/api/v1/tasks/{task['id']}/approval/request",
            json=_request_body(env, env["second"], version=payload["version"]),
        )
        assert reopened.status_code == 200, reopened.text
        assert reopened.json()["round"] == 2
        assert reopened.json()["state"] == "pending"
        assert [entry["decision"] for entry in reopened.json()["approvers"]] == ["pending"]


async def test_multi_approver_all_policy_and_terminal_states(authed_client, db_session) -> None:
    env = await _env(db_session, name="Policy", prefix="POL")
    async with authed_client(env["owner"]) as client:
        task = await _create(client, env)
        requested = await client.post(
            f"/api/v1/tasks/{task['id']}/approval/request",
            json=_request_body(
                env, env["approver"], env["second"], policy="all", version=task["version"]
            ),
        )
        assert requested.status_code == 200, requested.text
        version = requested.json()["version"]

    async with authed_client(env["approver"]) as client:
        first = await client.post(
            f"/api/v1/tasks/{task['id']}/approval/decide",
            json={"decision": "approved", "expected_version": version},
        )
        assert first.status_code == 200, first.text
        # all policy: one approval is not enough.
        assert first.json()["state"] == "pending"
        version = first.json()["version"]

    async with authed_client(env["second"]) as client:
        changes = await client.post(
            f"/api/v1/tasks/{task['id']}/approval/decide",
            json={
                "decision": "changes_requested",
                "note": "Add tests",
                "expected_version": version,
            },
        )
        assert changes.status_code == 200, changes.text
        assert changes.json()["state"] == "changes_requested"
        version = changes.json()["version"]

    async with authed_client(env["owner"]) as client:
        reopened = await client.post(
            f"/api/v1/tasks/{task['id']}/approval/request",
            json=_request_body(env, env["approver"], env["second"], policy="all", version=version),
        )
        assert reopened.status_code == 200, reopened.text
        version = reopened.json()["version"]

    async with authed_client(env["approver"]) as client:
        rejected = await client.post(
            f"/api/v1/tasks/{task['id']}/approval/decide",
            json={"decision": "rejected", "expected_version": version},
        )
        assert rejected.status_code == 200, rejected.text
        assert rejected.json()["state"] == "rejected"


async def test_permissions_visibility_and_version_conflicts(authed_client, db_session) -> None:
    env = await _env(db_session, name="Perm", prefix="PRM")
    async with authed_client(env["owner"]) as client:
        task = await _create(client, env)

    async with authed_client(env["viewer"]) as client:
        denied = await client.post(
            f"/api/v1/tasks/{task['id']}/approval/request",
            json=_request_body(env, env["approver"], version=task["version"]),
        )
        assert denied.status_code == 403
        assert denied.json()["code"] == "forbidden"

    async with authed_client(env["outsider"]) as client:
        hidden = await client.get(f"/api/v1/tasks/{task['id']}/approval")
        assert hidden.status_code == 404

    async with authed_client(env["owner"]) as client:
        outsider = await client.post(
            f"/api/v1/tasks/{task['id']}/approval/request",
            json=_request_body(env, env["outsider"], version=task["version"]),
        )
        assert outsider.status_code == 422
        assert outsider.json()["code"] == "not_project_member"

        missing_version = await client.post(
            f"/api/v1/tasks/{task['id']}/approval/request",
            json={"approver_ids": [env["approver"].id]},
        )
        assert missing_version.status_code == 422

        requested = await client.post(
            f"/api/v1/tasks/{task['id']}/approval/request",
            json=_request_body(env, env["approver"], version=task["version"]),
        )
        assert requested.status_code == 200, requested.text
        version = requested.json()["version"]

        stale = await client.post(
            f"/api/v1/tasks/{task['id']}/approval/request",
            json=_request_body(env, env["second"], version=task["version"]),
        )
        assert stale.status_code == 409
        assert stale.json()["code"] == "version_conflict"

    async with authed_client(env["member"]) as client:
        not_approver = await client.post(
            f"/api/v1/tasks/{task['id']}/approval/decide",
            json={"decision": "approved", "expected_version": version},
        )
        assert not_approver.status_code == 403

    async with authed_client(env["owner"]) as client:
        cancelled = await client.post(
            f"/api/v1/tasks/{task['id']}/approval/cancel",
            json={"note": "Superseded", "expected_version": version},
        )
        assert cancelled.status_code == 200, cancelled.text
        assert cancelled.json()["state"] == "cancelled"
        version = cancelled.json()["version"]
        not_pending = await client.post(
            f"/api/v1/tasks/{task['id']}/approval/cancel",
            json={"expected_version": version},
        )
        assert not_pending.status_code == 409
        assert not_pending.json()["code"] == "approval_not_pending"


async def test_admin_override_and_approver_only_cancel(authed_client, db_session) -> None:
    env = await _env(db_session, name="Admin", prefix="ADM")
    async with authed_client(env["owner"]) as client:
        task = await _create(client, env)
        requested = await client.post(
            f"/api/v1/tasks/{task['id']}/approval/request",
            json=_request_body(env, env["approver"], version=task["version"]),
        )
        version = requested.json()["version"]

    # A non-approver approver-side user cannot cancel, but the admin can
    # override the decision without being an approver.
    async with authed_client(env["approver"]) as client:
        forbidden = await client.post(
            f"/api/v1/tasks/{task['id']}/approval/cancel",
            json={"expected_version": version},
        )
        assert forbidden.status_code == 403

    async with authed_client(env["owner"]) as client:
        override = await client.post(
            f"/api/v1/tasks/{task['id']}/approval/decide",
            json={"decision": "rejected", "note": "Admin override", "expected_version": version},
        )
        assert override.status_code == 200, override.text
        assert override.json()["state"] == "rejected"
        history = override.json()["history"][0]
        assert history["action"] == "rejected"


async def test_notifications_inbox_mutes_and_dedupe(authed_client, db_session) -> None:
    env = await _env(db_session, name="Notify", prefix="NTF")
    async with authed_client(env["owner"]) as client:
        task = await _create(client, env)
        requested = await client.post(
            f"/api/v1/tasks/{task['id']}/approval/request",
            json=_request_body(env, env["approver"], version=task["version"], note="Sign"),
        )
        assert requested.status_code == 200, requested.text
        version = requested.json()["version"]

    rows = (
        await db_session.scalars(
            select(Notification).where(
                Notification.user_id == env["approver"].id,
                Notification.type == "approval_requested",
            )
        )
    ).all()
    assert len(rows) == 1
    activity = await db_session.get(ActivityEvent, rows[0].activity_id)
    assert activity is not None and activity.verb == "task.approval_requested"

    async with authed_client(env["approver"]) as client:
        inbox = await client.get("/api/v1/inbox")
        assert any(entry["task_id"] == task["id"] for entry in inbox.json()["items"])
        filtered = await client.get("/api/v1/inbox?type=approval")
        assert any(entry["task_id"] == task["id"] for entry in filtered.json()["items"])

    mute = NotificationMute(user_id=env["approver"].id, project_id=env["project"].id)
    db_session.add(mute)
    await db_session.commit()
    try:
        async with authed_client(env["approver"]) as client:
            muted = await client.get("/api/v1/inbox")
            assert all(entry["task_id"] != task["id"] for entry in muted.json()["items"])
    finally:
        await db_session.delete(mute)
        await db_session.commit()

    preference = NotificationPreference(user_id=env["approver"].id, in_app_enabled=False)
    db_session.add(preference)
    await db_session.commit()
    try:
        async with authed_client(env["approver"]) as client:
            disabled = await client.get("/api/v1/inbox")
            assert disabled.json()["items"] == []
    finally:
        await db_session.delete(preference)
        await db_session.commit()

    # Repeating the decision is a conflict, so a retried event can never fan
    # out a second notification for the same activity row.
    async with authed_client(env["approver"]) as client:
        decided = await client.post(
            f"/api/v1/tasks/{task['id']}/approval/decide",
            json={"decision": "approved", "expected_version": version},
        )
        assert decided.status_code == 200, decided.text
        again = await client.post(
            f"/api/v1/tasks/{task['id']}/approval/decide",
            json={"decision": "approved", "expected_version": decided.json()["version"]},
        )
        assert again.status_code == 409
        assert again.json()["code"] == "approval_not_pending"


async def test_pending_approvals_list_and_task_filters(authed_client, db_session) -> None:
    env = await _env(db_session, name="List", prefix="LST")
    async with authed_client(env["owner"]) as client:
        task = await _create(client, env)
        requested = await client.post(
            f"/api/v1/tasks/{task['id']}/approval/request",
            json=_request_body(env, env["approver"], version=task["version"]),
        )
        version = requested.json()["version"]

    async with authed_client(env["approver"]) as client:
        mine = await client.get("/api/v1/approvals?approver_id=me")
        assert mine.status_code == 200, mine.text
        assert [item["task_id"] for item in mine.json()["items"]] == [task["id"]]
        item = mine.json()["items"][0]
        assert item["task_key"] == task["key"]
        assert item["state"] == "pending"
        assert item["my_decision"] == "pending"

        workspace_list = await client.get(
            f"/api/v1/approvals?workspace_id={env['workspace'].id}&state=all"
        )
        assert workspace_list.status_code == 200
        assert workspace_list.json()["items"]

        filtered = await client.get(
            f"/api/v1/projects/{env['project'].id}/tasks?approval_state=pending&approver_id=me"
        )
        assert [row["id"] for row in filtered.json()["items"]] == [task["id"]]

    async with authed_client(env["outsider"]) as client:
        hidden = await client.get(f"/api/v1/approvals?project_id={env['project'].id}")
        assert hidden.status_code == 404

    async with authed_client(env["approver"]) as client:
        decided = await client.post(
            f"/api/v1/tasks/{task['id']}/approval/decide",
            json={"decision": "approved", "expected_version": version},
        )
        assert decided.status_code == 200, decided.text
        pending = await client.get("/api/v1/approvals?approver_id=me")
        assert pending.json()["items"] == []
        approved = await client.get(
            f"/api/v1/projects/{env['project'].id}/tasks?approval_state=approved"
        )
        assert [row["id"] for row in approved.json()["items"]] == [task["id"]]
        none = await client.get(
            f"/api/v1/projects/{env['project'].id}/tasks?approval_state=not_required"
        )
        assert all(row["id"] != task["id"] for row in none.json()["items"])


async def test_saved_view_accepts_approval_criteria(authed_client, db_session) -> None:
    env = await _env(db_session, name="Saved", prefix="SVD")
    async with authed_client(env["owner"]) as client:
        created = await client.post(
            "/api/v1/saved-filters",
            json={
                "name": "Pending approvals",
                "project_id": env["project"].id,
                "criteria": {"approval_state": ["pending"], "approver_id": "me"},
            },
        )
        assert created.status_code == 201, created.text
        assert created.json()["criteria"] == {
            "approval_state": ["pending"],
            "approver_id": "me",
        }
        invalid = await client.post(
            "/api/v1/saved-filters",
            json={"name": "Bad", "criteria": {"approval_state": ["bogus"]}},
        )
        assert invalid.status_code == 422


async def test_approval_webhook_catalogue_mapping() -> None:
    assert event_type_for_verb("task.approval_requested") == "task.approval_requested"
    assert event_type_for_verb("task.approval_approved") == "task.approval_decided"
    assert event_type_for_verb("task.approval_changes_requested") == "task.approval_decided"
    assert event_type_for_verb("task.approval_rejected") == "task.approval_decided"
    assert event_type_for_verb("task.approval_cancelled") == "task.approval_cancelled"


async def test_approval_rows_are_project_scoped(authed_client, db_session) -> None:
    env = await _env(db_session, name="Scope", prefix="SCP")
    async with authed_client(env["owner"]) as client:
        task = await _create(client, env)
        requested = await client.post(
            f"/api/v1/tasks/{task['id']}/approval/request",
            json=_request_body(env, env["approver"], version=task["version"]),
        )
        assert requested.status_code == 200

    approval = await db_session.scalar(
        select(TaskApproval).where(TaskApproval.task_id == task["id"])
    )
    assert approval is not None and approval.state == "pending"
    approvers = (
        await db_session.scalars(
            select(TaskApprovalApprover).where(TaskApprovalApprover.approval_id == approval.id)
        )
    ).all()
    assert [entry.user_id for entry in approvers] == [env["approver"].id]
