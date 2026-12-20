"""Workspace endpoints: creation, membership matrix and last-owner protection."""

from __future__ import annotations

import httpx

from tests.api_helpers import (
    add_project_member,
    add_workspace_member,
    create_project,
    create_seeded_project,
    create_user,
    create_workspace,
)
from tests.api_helpers import create_task as create_task_row


async def test_unauthenticated_workspace_request_is_401(
    client: httpx.AsyncClient, override_get_session: None, db_session, app, session_factory
) -> None:
    # Setup completed (as any seeded-user instance is), so the fail-closed
    # gate passes and the real auth dependency answers 401.
    app.state.session_factory = session_factory
    from app.models import SetupState, utcnow

    db_session.add(SetupState(id=1, completed_at=utcnow()))
    await db_session.commit()
    response = await client.get("/api/v1/workspaces")
    assert response.status_code == 401
    assert response.json()["code"] == "unauthorized"


async def test_creator_becomes_owner(authed_client, db_session) -> None:
    alice = await create_user(db_session, "alice")
    async with authed_client(alice) as client:
        created = await client.post("/api/v1/workspaces", json={"name": "Acme Corp"})
        assert created.status_code == 201
        body = created.json()
        assert body["slug"] == "acme-corp"
        assert body["role"] == "owner"

        listed = await client.get("/api/v1/workspaces")
        assert [item["id"] for item in listed.json()["items"]] == [body["id"]]
        assert listed.json()["items"][0]["role"] == "owner"

        fetched = await client.get(f"/api/v1/workspaces/{body['id']}")
        assert fetched.status_code == 200


async def test_derived_slugs_stay_unique(authed_client, db_session) -> None:
    alice = await create_user(db_session, "alice")
    async with authed_client(alice) as client:
        first = await client.post("/api/v1/workspaces", json={"name": "Same Name"})
        second = await client.post("/api/v1/workspaces", json={"name": "Same Name"})
        assert first.status_code == 201
        assert second.status_code == 201
        assert first.json()["slug"] == "same-name"
        assert second.json()["slug"] == "same-name-2"


async def test_workspace_read_and_write_roles(authed_client, db_session) -> None:
    owner = await create_user(db_session, "owner")
    admin = await create_user(db_session, "admin")
    member = await create_user(db_session, "member")
    viewer = await create_user(db_session, "viewer")
    outsider = await create_user(db_session, "outsider")
    workspace = await create_workspace(db_session, name="Roles")
    await add_workspace_member(db_session, workspace, owner, "owner")
    await add_workspace_member(db_session, workspace, admin, "admin")
    await add_workspace_member(db_session, workspace, member, "member")
    await add_workspace_member(db_session, workspace, viewer, "viewer")

    path = f"/api/v1/workspaces/{workspace.id}"
    async with authed_client(outsider) as client:
        assert (await client.get(path)).status_code == 404
        assert (await client.get(f"{path}/members")).status_code == 404

    async with authed_client(viewer) as client:
        assert (await client.get(path)).status_code == 200
        assert (await client.get(f"{path}/members")).status_code == 200
        assert (await client.patch(path, json={"name": "Nope"})).status_code == 403

    async with authed_client(member) as client:
        assert (await client.patch(path, json={"name": "Nope"})).status_code == 403

    async with authed_client(admin) as client:
        renamed = await client.patch(path, json={"name": "Renamed"})
        assert renamed.status_code == 200
        assert renamed.json()["name"] == "Renamed"
        assert renamed.json()["role"] == "admin"

    async with authed_client(owner) as client:
        described = await client.patch(path, json={"description": "Team space"})
        assert described.status_code == 200
        assert described.json()["description"] == "Team space"


async def test_only_owner_may_delete_workspace_and_deletion_hides_projects(
    authed_client, db_session
) -> None:
    owner = await create_user(db_session, "owner")
    admin = await create_user(db_session, "admin")
    workspace = await create_workspace(db_session, name="Disposable")
    await add_workspace_member(db_session, workspace, owner, "owner")
    await add_workspace_member(db_session, workspace, admin, "admin")
    project = await create_project(db_session, workspace, name="Child", key_prefix="CHD")
    await add_project_member(db_session, project, owner, "owner")

    async with authed_client(admin) as client:
        assert (await client.delete(f"/api/v1/workspaces/{workspace.id}")).status_code == 403
    async with authed_client(owner) as client:
        assert (await client.delete(f"/api/v1/workspaces/{workspace.id}")).status_code == 204
        assert (await client.get(f"/api/v1/workspaces/{workspace.id}")).status_code == 404
        assert (await client.get(f"/api/v1/projects/{project.id}")).status_code == 404


async def test_member_management_requires_admin(authed_client, db_session) -> None:
    owner = await create_user(db_session, "owner")
    admin = await create_user(db_session, "admin")
    member = await create_user(db_session, "member")
    target = await create_user(db_session, "target")
    workspace = await create_workspace(db_session, name="Members")
    await add_workspace_member(db_session, workspace, owner, "owner")
    await add_workspace_member(db_session, workspace, admin, "admin")
    await add_workspace_member(db_session, workspace, member, "member")

    path = f"/api/v1/workspaces/{workspace.id}/members"
    async with authed_client(member) as client:
        denied = await client.post(path, json={"user_id": target.id, "role": "viewer"})
        assert denied.status_code == 403
    async with authed_client(admin) as client:
        added = await client.post(path, json={"user_id": target.id, "role": "viewer"})
        assert added.status_code == 201
        assert added.json()["role"] == "viewer"

        duplicate = await client.post(path, json={"user_id": target.id, "role": "member"})
        assert duplicate.status_code == 409
        assert duplicate.json()["code"] == "member_exists"

        missing = await client.post(path, json={"user_id": 99999, "role": "viewer"})
        assert missing.status_code == 404

        promoted = await client.patch(f"{path}/{target.id}", json={"role": "member"})
        assert promoted.status_code == 200
        assert promoted.json()["role"] == "member"

        removed = await client.delete(f"{path}/{target.id}")
        assert removed.status_code == 204


async def test_admin_cannot_grant_or_manage_owners(authed_client, db_session) -> None:
    owner = await create_user(db_session, "owner")
    admin = await create_user(db_session, "admin")
    target = await create_user(db_session, "target")
    instance_admin = await create_user(db_session, "instance-admin", is_instance_admin=True)
    workspace = await create_workspace(db_session, name="Rank")
    await add_workspace_member(db_session, workspace, owner, "owner")
    await add_workspace_member(db_session, workspace, admin, "admin")

    path = f"/api/v1/workspaces/{workspace.id}/members"
    async with authed_client(admin) as client:
        demote_owner = await client.patch(f"{path}/{owner.id}", json={"role": "member"})
        assert demote_owner.status_code == 403
        remove_owner = await client.delete(f"{path}/{owner.id}")
        assert remove_owner.status_code == 403
        grant_owner = await client.post(path, json={"user_id": target.id, "role": "owner"})
        assert grant_owner.status_code == 403
        grant_admin = await client.post(path, json={"user_id": target.id, "role": "admin"})
        assert grant_admin.status_code == 403
        # Below own rank is allowed.
        add_member = await client.post(path, json={"user_id": target.id, "role": "member"})
        assert add_member.status_code == 201

    async with authed_client(owner) as client:
        self_change = await client.patch(f"{path}/{owner.id}", json={"role": "admin"})
        assert self_change.status_code == 409
        assert self_change.json()["code"] == "cannot_change_own_role"
        granted = await client.post(path, json={"user_id": target.id, "role": "owner"})
        assert granted.status_code == 409  # already a member

    # Owner can mint another owner; the instance admin inherits the bypass.
    fresh = await create_user(db_session, "fresh-owner")
    async with authed_client(owner) as client:
        granted = await client.post(path, json={"user_id": fresh.id, "role": "owner"})
        assert granted.status_code == 201
        assert granted.json()["role"] == "owner"
    async with authed_client(instance_admin) as client:
        promoted = await client.patch(f"{path}/{fresh.id}", json={"role": "admin"})
        assert promoted.status_code == 200


async def test_instance_admin_cannot_orphan_workspace_ownership(authed_client, db_session) -> None:
    owner = await create_user(db_session, "owner")
    instance_admin = await create_user(db_session, "instance-admin", is_instance_admin=True)
    workspace = await create_workspace(db_session, name="Instance Ownership")
    await add_workspace_member(db_session, workspace, owner, "owner")
    path = f"/api/v1/workspaces/{workspace.id}/members"

    async with authed_client(instance_admin) as client:
        # Instance admins bypass rank checks but never the last-owner invariant.
        demote = await client.patch(f"{path}/{owner.id}", json={"role": "member"})
        assert demote.status_code == 409
        assert demote.json()["code"] == "last_owner"
        remove = await client.delete(f"{path}/{owner.id}")
        assert remove.status_code == 409
        assert remove.json()["code"] == "last_owner"


async def test_owner_self_change_is_refused_and_last_owner_is_removal_protected(
    authed_client, db_session
) -> None:
    owner = await create_user(db_session, "owner")
    successor = await create_user(db_session, "successor")
    workspace = await create_workspace(db_session, name="Ownership")
    await add_workspace_member(db_session, workspace, owner, "owner")
    path = f"/api/v1/workspaces/{workspace.id}/members"

    async with authed_client(owner) as client:
        self_demote = await client.patch(f"{path}/{owner.id}", json={"role": "admin"})
        assert self_demote.status_code == 409
        assert self_demote.json()["code"] == "cannot_change_own_role"

        remove = await client.delete(f"{path}/{owner.id}")
        assert remove.status_code == 409
        assert remove.json()["code"] == "last_owner"

        added = await client.post(path, json={"user_id": successor.id, "role": "owner"})
        assert added.status_code == 201

        removed = await client.delete(f"{path}/{owner.id}")
        assert removed.status_code == 204


async def test_duplicate_workspace_slug_at_flush_maps_to_409(
    authed_client, db_session, monkeypatch
) -> None:
    from app.services import workspaces as workspaces_service

    alice = await create_user(db_session, "alice")
    await create_workspace(db_session, name="Taken", slug="taken")

    async def _not_taken(db, slug: str) -> bool:  # noqa: ANN001 - test double
        return False

    monkeypatch.setattr(workspaces_service, "workspace_slug_taken", _not_taken)
    async with authed_client(alice) as client:
        response = await client.post(
            "/api/v1/workspaces", json={"name": "Taken Again", "slug": "taken"}
        )
        assert response.status_code == 409
        assert response.json()["code"] == "slug_taken"


async def test_removing_workspace_member_also_removes_project_access(
    authed_client, db_session
) -> None:
    """I1: removal must not leave a surviving project_member row behind."""
    owner = await create_user(db_session, "owner")
    member = await create_user(db_session, "member")
    workspace = await create_workspace(db_session, name="Main WS")
    await add_workspace_member(db_session, workspace, owner, "owner")
    await add_workspace_member(db_session, workspace, member, "member")
    project, board, todo, _doing, _done = await create_seeded_project(
        db_session, workspace, name="Main Project", key_prefix="MAIN"
    )
    await add_project_member(db_session, project, owner, "owner")
    await add_project_member(db_session, project, member, "member")
    task = await create_task_row(db_session, project, todo, owner, title="Main task")

    other_workspace = await create_workspace(db_session, name="Other WS")
    await add_workspace_member(db_session, other_workspace, member, "member")
    other_project, _b, other_todo, _d, _d2 = await create_seeded_project(
        db_session, other_workspace, name="Other Project", key_prefix="OTHR"
    )
    await add_project_member(db_session, other_project, member, "member")
    other_task = await create_task_row(
        db_session, other_project, other_todo, member, title="Other task"
    )

    async with authed_client(member) as client:
        assert (await client.get(f"/api/v1/projects/{project.id}")).status_code == 200
        assert (await client.get(f"/api/v1/tasks/{task.id}")).status_code == 200

    async with authed_client(owner) as client:
        removed = await client.delete(f"/api/v1/workspaces/{workspace.id}/members/{member.id}")
        assert removed.status_code == 204, removed.text

    async with authed_client(member) as client:
        assert (await client.get(f"/api/v1/projects/{project.id}")).status_code == 404
        assert (await client.get(f"/api/v1/tasks/{task.id}")).status_code == 404
        columns = await client.get(f"/api/v1/projects/{project.id}/boards/{board.id}/columns")
        assert columns.status_code == 404
        # The other workspace is untouched.
        assert (await client.get(f"/api/v1/projects/{other_project.id}")).status_code == 200
        assert (await client.get(f"/api/v1/tasks/{other_task.id}")).status_code == 200


async def test_workspace_and_member_lists_paginate(authed_client, db_session) -> None:
    owner = await create_user(db_session, "list-owner")
    workspace = await create_workspace(db_session, name="List Paging")
    await add_workspace_member(db_session, workspace, owner, "owner")
    for index in range(3):
        member = await create_user(db_session, f"list-member-{index}")
        await add_workspace_member(db_session, workspace, member, "member")

    async with authed_client(owner) as client:
        workspaces = await client.get("/api/v1/workspaces", params={"limit": 1})
        assert [item["id"] for item in workspaces.json()["items"]] == [workspace.id]
        first_page = await client.get(
            f"/api/v1/workspaces/{workspace.id}/members", params={"limit": 2}
        )
        assert len(first_page.json()["items"]) == 2
        second_page = await client.get(
            f"/api/v1/workspaces/{workspace.id}/members", params={"limit": 2, "offset": 2}
        )
        assert len(second_page.json()["items"]) == 2
        full = await client.get(f"/api/v1/workspaces/{workspace.id}/members")
        assert len(full.json()["items"]) == 4
