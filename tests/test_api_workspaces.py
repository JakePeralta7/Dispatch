"""Workspace endpoints: creation, membership matrix and last-owner protection."""

from __future__ import annotations

import httpx

from tests.api_helpers import (
    add_project_member,
    add_workspace_member,
    create_project,
    create_user,
    create_workspace,
)


async def test_unauthenticated_workspace_request_is_501(
    client: httpx.AsyncClient, override_get_session: None
) -> None:
    response = await client.get("/api/v1/workspaces")
    assert response.status_code == 501
    assert response.json()["code"] == "not_implemented"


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


async def test_admin_manages_members_but_cannot_break_ownership(authed_client, db_session) -> None:
    owner = await create_user(db_session, "owner")
    admin = await create_user(db_session, "admin")
    target = await create_user(db_session, "target")
    workspace = await create_workspace(db_session, name="Rank")
    await add_workspace_member(db_session, workspace, owner, "owner")
    await add_workspace_member(db_session, workspace, admin, "admin")

    path = f"/api/v1/workspaces/{workspace.id}/members"
    async with authed_client(admin) as client:
        demote_sole_owner = await client.patch(f"{path}/{owner.id}", json={"role": "member"})
        assert demote_sole_owner.status_code == 409
        assert demote_sole_owner.json()["code"] == "last_owner"

        added = await client.post(path, json={"user_id": target.id, "role": "owner"})
        assert added.status_code == 201
        assert added.json()["role"] == "owner"

        # Two owners now: demoting one is allowed and ownership survives.
        demoted = await client.patch(f"{path}/{owner.id}", json={"role": "member"})
        assert demoted.status_code == 200


async def test_last_owner_cannot_be_removed_or_demoted(authed_client, db_session) -> None:
    owner = await create_user(db_session, "owner")
    successor = await create_user(db_session, "successor")
    workspace = await create_workspace(db_session, name="Ownership")
    await add_workspace_member(db_session, workspace, owner, "owner")
    path = f"/api/v1/workspaces/{workspace.id}/members"

    async with authed_client(owner) as client:
        demote = await client.patch(f"{path}/{owner.id}", json={"role": "admin"})
        assert demote.status_code == 409
        assert demote.json()["code"] == "last_owner"

        remove = await client.delete(f"{path}/{owner.id}")
        assert remove.status_code == 409
        assert remove.json()["code"] == "last_owner"

        added = await client.post(path, json={"user_id": successor.id, "role": "owner"})
        assert added.status_code == 201

        removed = await client.delete(f"{path}/{owner.id}")
        assert removed.status_code == 204
