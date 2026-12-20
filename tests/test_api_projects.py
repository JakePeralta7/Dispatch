"""Project creation seeding, visibility matrix, CRUD and membership rules."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.models import (
    Board,
    ProjectMember,
    ProjectTaskSequence,
    TaskStatus,
    utcnow,
)
from tests.api_helpers import (
    add_project_member,
    add_workspace_member,
    create_project,
    create_sequence,
    create_status,
    create_user,
    create_workspace,
    error_fields,
)


async def test_project_member_list_paginates(authed_client, db_session) -> None:
    owner = await create_user(db_session, "paging-owner")
    workspace = await create_workspace(db_session, name="Paging Projects")
    await add_workspace_member(db_session, workspace, owner, "owner")
    project = await create_project(db_session, workspace, name="Paging", key_prefix="PGP")
    await add_project_member(db_session, project, owner, "owner")
    for index in range(2):
        member = await create_user(db_session, f"paging-member-{index}")
        await add_project_member(db_session, project, member, "member")

    async with authed_client(owner) as client:
        full = await client.get(f"/api/v1/projects/{project.id}/members")
        assert len(full.json()["items"]) == 3
        page = await client.get(
            f"/api/v1/projects/{project.id}/members", params={"limit": 2, "offset": 1}
        )
        assert len(page.json()["items"]) == 2


async def _workspace_with_owner(db_session, *, name: str = "Projects"):
    owner = await create_user(db_session, f"owner-{name.lower()}")
    workspace = await create_workspace(db_session, name=name)
    await add_workspace_member(db_session, workspace, owner, "owner")
    return owner, workspace


async def test_project_creation_seeds_board_statuses_sequence_and_owner(
    authed_client, db_session
) -> None:
    owner, workspace = await _workspace_with_owner(db_session)
    async with authed_client(owner) as client:
        created = await client.post(
            f"/api/v1/workspaces/{workspace.id}/projects",
            json={"name": "Website", "key_prefix": "web", "description": "The site"},
        )
        assert created.status_code == 201
        body = created.json()
        assert body["key_prefix"] == "WEB"
        assert body["slug"] == "website"
        # A workspace owner is an effective project admin, never project owner.
        assert body["role"] == "admin"

    project_id = body["id"]
    boards = (await db_session.scalars(select(Board).where(Board.project_id == project_id))).all()
    assert len(boards) == 1
    assert boards[0].name == "Board"
    assert boards[0].is_default is True

    statuses = (
        await db_session.scalars(
            select(TaskStatus)
            .where(TaskStatus.project_id == project_id)
            .order_by(TaskStatus.position_key)
        )
    ).all()
    assert [status.name for status in statuses] == ["Todo", "In Progress", "Done"]
    assert [status.category for status in statuses] == ["todo", "in_progress", "done"]
    assert [status.is_default for status in statuses] == [True, False, False]
    keys = [status.position_key for status in statuses]
    assert keys == sorted(keys) and len(set(keys)) == 3

    sequence = await db_session.get(ProjectTaskSequence, project_id)
    assert sequence is not None and sequence.next_number == 1

    membership = await db_session.get(ProjectMember, (project_id, owner.id))
    assert membership is not None and membership.role == "owner"


async def test_plain_workspace_member_creates_project_as_project_owner(
    authed_client, db_session
) -> None:
    owner = await create_user(db_session, "owner")
    member = await create_user(db_session, "member")
    workspace = await create_workspace(db_session, name="Member Projects")
    await add_workspace_member(db_session, workspace, owner, "owner")
    await add_workspace_member(db_session, workspace, member, "member")

    async with authed_client(member) as client:
        created = await client.post(
            f"/api/v1/workspaces/{workspace.id}/projects",
            json={"name": "Member Project", "key_prefix": "MEM"},
        )
        assert created.status_code == 201
        assert created.json()["role"] == "owner"


@pytest.mark.parametrize("prefix", ["a", "TOOLONG", "A-B", "A B"])
async def test_invalid_key_prefix_is_a_friendly_422(authed_client, db_session, prefix: str) -> None:
    owner, workspace = await _workspace_with_owner(db_session, name=f"Prefix {prefix}")
    async with authed_client(owner) as client:
        response = await client.post(
            f"/api/v1/workspaces/{workspace.id}/projects",
            json={"name": "Bad Prefix", "key_prefix": prefix},
        )
        assert response.status_code == 422
        assert response.json()["code"] == "invalid_key_prefix"
        assert "key_prefix" in error_fields(response.json())


async def test_duplicate_key_prefix_is_409(authed_client, db_session) -> None:
    owner, workspace = await _workspace_with_owner(db_session, name="Duplicates")
    async with authed_client(owner) as client:
        first = await client.post(
            f"/api/v1/workspaces/{workspace.id}/projects",
            json={"name": "One", "key_prefix": "DUP"},
        )
        assert first.status_code == 201
        second = await client.post(
            f"/api/v1/workspaces/{workspace.id}/projects",
            json={"name": "Two", "key_prefix": "dup"},
        )
        assert second.status_code == 409
        assert second.json()["code"] == "key_prefix_taken"


async def test_create_requires_workspace_membership_of_member_rank(
    authed_client, db_session
) -> None:
    owner = await create_user(db_session, "owner")
    viewer = await create_user(db_session, "viewer")
    outsider = await create_user(db_session, "outsider")
    workspace = await create_workspace(db_session, name="Create Rules")
    await add_workspace_member(db_session, workspace, owner, "owner")
    await add_workspace_member(db_session, workspace, viewer, "viewer")

    path = f"/api/v1/workspaces/{workspace.id}/projects"
    async with authed_client(viewer) as client:
        denied = await client.post(path, json={"name": "No", "key_prefix": "NO"})
        assert denied.status_code == 403
    async with authed_client(outsider) as client:
        invisible = await client.post(path, json={"name": "No", "key_prefix": "NO"})
        assert invisible.status_code == 404


async def test_project_visibility_and_effective_role_table(authed_client, db_session) -> None:
    owner = await create_user(db_session, "owner")
    workspace_admin = await create_user(db_session, "workspace-admin")
    plain_member = await create_user(db_session, "plain-member")
    project_owner = await create_user(db_session, "project-owner")
    project_admin = await create_user(db_session, "project-admin")
    project_member = await create_user(db_session, "project-member")
    project_viewer = await create_user(db_session, "project-viewer")
    outsider = await create_user(db_session, "outsider")
    instance_admin = await create_user(db_session, "instance-admin", is_instance_admin=True)

    workspace = await create_workspace(db_session, name="Visibility")
    await add_workspace_member(db_session, workspace, owner, "owner")
    await add_workspace_member(db_session, workspace, workspace_admin, "admin")
    await add_workspace_member(db_session, workspace, plain_member, "member")
    await add_workspace_member(db_session, workspace, project_owner, "member")
    project = await create_project(db_session, workspace, name="Hidden", key_prefix="VIS")
    await add_project_member(db_session, project, project_owner, "owner")
    await add_project_member(db_session, project, project_admin, "admin")
    await add_project_member(db_session, project, project_member, "member")
    await add_project_member(db_session, project, project_viewer, "viewer")

    path = f"/api/v1/projects/{project.id}"
    expectations = {
        owner: ("admin", 200),
        workspace_admin: ("admin", 200),
        project_owner: ("owner", 200),
        project_admin: ("admin", 200),
        project_member: ("member", 200),
        project_viewer: ("viewer", 200),
        instance_admin: ("owner", 200),
    }
    for user, (role, status) in expectations.items():
        async with authed_client(user) as client:
            response = await client.get(path)
            assert response.status_code == status, user.username
            assert response.json()["role"] == role, user.username

    for user in (plain_member, outsider):
        async with authed_client(user) as client:
            assert (await client.get(path)).status_code == 404, user.username

    # A project member outside the workspace still sees the project…
    external_member = await create_user(db_session, "external-member")
    await add_project_member(db_session, project, external_member, "member")
    async with authed_client(external_member) as client:
        assert (await client.get(path)).status_code == 200
        # …but workspace-scoped routes remain invisible.
        assert (await client.get(f"/api/v1/workspaces/{workspace.id}")).status_code == 404


async def test_cross_workspace_and_deleted_resources_are_404(authed_client, db_session) -> None:
    owner, workspace = await _workspace_with_owner(db_session, name="Home")
    project = await create_project(db_session, workspace, name="Home Project", key_prefix="HOME")
    other_owner = await create_user(db_session, "other-owner")
    other_workspace = await create_workspace(db_session, name="Other")
    await add_workspace_member(db_session, other_workspace, other_owner, "owner")
    other_project = await create_project(
        db_session, other_workspace, name="Other Project", key_prefix="OTHER"
    )

    async with authed_client(owner) as client:
        assert (await client.get(f"/api/v1/projects/{other_project.id}")).status_code == 404
        assert (
            await client.get(f"/api/v1/workspaces/{other_workspace.id}/projects")
        ).status_code == 404

        project.deleted_at = utcnow()
        await db_session.commit()
        assert (await client.get(f"/api/v1/projects/{project.id}")).status_code == 404
        listed = await client.get(f"/api/v1/workspaces/{workspace.id}/projects")
        assert project.id not in [item["id"] for item in listed.json()["items"]]

        workspace.deleted_at = utcnow()
        await db_session.commit()
        assert (await client.get(f"/api/v1/workspaces/{workspace.id}")).status_code == 404
        assert (await client.get(f"/api/v1/projects/{project.id}")).status_code == 404


async def test_project_lists_follow_membership(authed_client, db_session) -> None:
    owner = await create_user(db_session, "owner")
    workspace_admin = await create_user(db_session, "workspace-admin")
    member = await create_user(db_session, "member")
    viewer = await create_user(db_session, "viewer")
    outsider = await create_user(db_session, "outsider")
    instance_admin = await create_user(db_session, "instance-admin", is_instance_admin=True)
    workspace = await create_workspace(db_session, name="Lists")
    await add_workspace_member(db_session, workspace, owner, "owner")
    await add_workspace_member(db_session, workspace, workspace_admin, "admin")
    await add_workspace_member(db_session, workspace, member, "member")
    await add_workspace_member(db_session, workspace, viewer, "viewer")
    project = await create_project(db_session, workspace, name="Listed", key_prefix="LIST")
    await add_project_member(db_session, project, viewer, "viewer")

    workspace_path = f"/api/v1/workspaces/{workspace.id}/projects"
    async with authed_client(owner) as client:
        assert [item["id"] for item in (await client.get(workspace_path)).json()["items"]] == [
            project.id
        ]
    async with authed_client(workspace_admin) as client:
        assert [item["id"] for item in (await client.get(workspace_path)).json()["items"]] == [
            project.id
        ]
    async with authed_client(instance_admin) as client:
        assert [item["id"] for item in (await client.get(workspace_path)).json()["items"]] == [
            project.id
        ]
        assert [item["id"] for item in (await client.get("/api/v1/projects")).json()["items"]] == [
            project.id
        ]
    async with authed_client(member) as client:
        assert (await client.get(workspace_path)).json()["items"] == []
        assert (await client.get("/api/v1/projects")).json()["items"] == []
    async with authed_client(viewer) as client:
        assert [item["id"] for item in (await client.get(workspace_path)).json()["items"]] == [
            project.id
        ]
        assert [item["id"] for item in (await client.get("/api/v1/projects")).json()["items"]] == [
            project.id
        ]
    async with authed_client(outsider) as client:
        assert (await client.get(workspace_path)).status_code == 404
        assert (await client.get("/api/v1/projects")).json()["items"] == []


async def test_project_patch_archive_and_delete_roles(authed_client, db_session) -> None:
    workspace_owner = await create_user(db_session, "workspace-owner")
    workspace_admin = await create_user(db_session, "workspace-admin")
    project_owner = await create_user(db_session, "project-owner")
    project_admin = await create_user(db_session, "project-admin")
    project_member = await create_user(db_session, "project-member")
    project_viewer = await create_user(db_session, "project-viewer")
    outsider = await create_user(db_session, "outsider")
    workspace = await create_workspace(db_session, name="Writes")
    for user, role in (
        (workspace_owner, "owner"),
        (workspace_admin, "admin"),
        (project_owner, "member"),
        (project_admin, "member"),
        (project_member, "member"),
        (project_viewer, "member"),
    ):
        await add_workspace_member(db_session, workspace, user, role)
    project = await create_project(db_session, workspace, name="Writable", key_prefix="WRITE")
    for user, role in (
        (project_owner, "owner"),
        (project_admin, "admin"),
        (project_member, "member"),
        (project_viewer, "viewer"),
    ):
        await add_project_member(db_session, project, user, role)

    path = f"/api/v1/projects/{project.id}"
    async with authed_client(project_viewer) as client:
        assert (await client.patch(path, json={"name": "Nope"})).status_code == 403
        assert (await client.post(f"{path}/archive")).status_code == 403
        assert (await client.delete(path)).status_code == 403
    async with authed_client(project_member) as client:
        assert (await client.patch(path, json={"name": "Nope"})).status_code == 403
    async with authed_client(project_admin) as client:
        renamed = await client.patch(path, json={"name": "Renamed", "description": "D"})
        assert renamed.status_code == 200
        assert renamed.json()["name"] == "Renamed"
        archived = await client.post(f"{path}/archive")
        assert archived.status_code == 200 and archived.json()["is_archived"] is True
        # A project admin cannot promote themselves to owner, so cannot delete.
        self_promote = await client.patch(
            f"{path}/members/{project_admin.id}", json={"role": "owner"}
        )
        assert self_promote.status_code == 409
        assert self_promote.json()["code"] == "cannot_change_own_role"
        assert (await client.delete(path)).status_code == 403
    async with authed_client(project_owner) as client:
        unarchived = await client.patch(path, json={"is_archived": False})
        assert unarchived.status_code == 200 and unarchived.json()["is_archived"] is False
        assert (await client.delete(path)).status_code == 204
        assert (await client.get(path)).status_code == 404
        assert (await client.get(f"/api/v1/workspaces/{workspace.id}/projects")).json()[
            "items"
        ] == []

    second = await create_project(db_session, workspace, name="Second", key_prefix="SEC")
    async with authed_client(workspace_admin) as client:
        assert (await client.delete(f"/api/v1/projects/{second.id}")).status_code == 204

    third = await create_project(db_session, workspace, name="Third", key_prefix="THR")
    async with authed_client(outsider) as client:
        assert (await client.delete(f"/api/v1/projects/{third.id}")).status_code == 404


async def test_project_membership_rules(authed_client, db_session) -> None:
    owner = await create_user(db_session, "owner")
    project_admin = await create_user(db_session, "project-admin")
    project_member = await create_user(db_session, "project-member")
    viewer = await create_user(db_session, "viewer")
    target = await create_user(db_session, "target")
    outsider = await create_user(db_session, "outside-target")
    successor = await create_user(db_session, "successor")
    workspace = await create_workspace(db_session, name="Membership")
    for user, role in (
        # A project owner who is only a plain workspace member: the workspace
        # owner/admin bypass would otherwise cap the effective role at admin.
        (owner, "member"),
        (project_admin, "member"),
        (project_member, "member"),
        (viewer, "member"),
        (target, "member"),
        (successor, "member"),
    ):
        await add_workspace_member(db_session, workspace, user, role)
    project = await create_project(db_session, workspace, name="Members", key_prefix="MEMB")
    for user, role in (
        (owner, "owner"),
        (project_admin, "admin"),
        (project_member, "member"),
        (viewer, "viewer"),
    ):
        await add_project_member(db_session, project, user, role)

    path = f"/api/v1/projects/{project.id}/members"
    async with authed_client(viewer) as client:
        listed = await client.get(path)
        assert listed.status_code == 200
        assert {item["user_id"] for item in listed.json()["items"]} >= {owner.id, viewer.id}
        assert (
            await client.post(path, json={"user_id": target.id, "role": "member"})
        ).status_code == 403
        assert (
            await client.patch(f"{path}/{target.id}", json={"role": "viewer"})
        ).status_code == 403
    async with authed_client(project_member) as client:
        assert (
            await client.post(path, json={"user_id": target.id, "role": "member"})
        ).status_code == 403
    async with authed_client(outsider) as client:
        assert (
            await client.patch(f"{path}/{owner.id}", json={"role": "viewer"})
        ).status_code == 404
        assert (await client.delete(f"{path}/{owner.id}")).status_code == 404
    async with authed_client(project_admin) as client:
        added = await client.post(path, json={"user_id": target.id, "role": "member"})
        assert added.status_code == 201
        duplicate = await client.post(path, json={"user_id": target.id, "role": "member"})
        assert duplicate.status_code == 409
        promoted = await client.patch(f"{path}/{target.id}", json={"role": "viewer"})
        assert promoted.status_code == 200
        assert promoted.json()["role"] == "viewer"
        not_workspace_member = await client.post(
            path, json={"user_id": outsider.id, "role": "member"}
        )
        assert not_workspace_member.status_code == 422
        assert not_workspace_member.json()["code"] == "not_workspace_member"
        # Admins may not touch owners or mint owners.
        demote_owner = await client.patch(f"{path}/{owner.id}", json={"role": "admin"})
        assert demote_owner.status_code == 403
        remove_owner = await client.delete(f"{path}/{owner.id}")
        assert remove_owner.status_code == 403
        grant_owner = await client.post(path, json={"user_id": successor.id, "role": "owner"})
        assert grant_owner.status_code == 403
        self_change = await client.patch(f"{path}/{project_admin.id}", json={"role": "owner"})
        assert self_change.status_code == 409
        assert self_change.json()["code"] == "cannot_change_own_role"
        removed = await client.delete(f"{path}/{target.id}")
        assert removed.status_code == 204
    async with authed_client(owner) as client:
        self_change = await client.patch(f"{path}/{owner.id}", json={"role": "admin"})
        assert self_change.status_code == 409
        assert self_change.json()["code"] == "cannot_change_own_role"
        added = await client.post(path, json={"user_id": successor.id, "role": "owner"})
        assert added.status_code == 201
        assert (await client.delete(f"{path}/{owner.id}")).status_code == 204


async def test_instance_admin_cannot_orphan_project_ownership(authed_client, db_session) -> None:
    owner = await create_user(db_session, "owner")
    instance_admin = await create_user(db_session, "instance-admin", is_instance_admin=True)
    workspace = await create_workspace(db_session, name="Project Ownership")
    await add_workspace_member(db_session, workspace, owner, "owner")
    project = await create_project(db_session, workspace, name="Sole Owner", key_prefix="SOLE")
    await add_project_member(db_session, project, owner, "owner")
    path = f"/api/v1/projects/{project.id}/members"

    async with authed_client(instance_admin) as client:
        demote = await client.patch(f"{path}/{owner.id}", json={"role": "admin"})
        assert demote.status_code == 409
        assert demote.json()["code"] == "last_owner"
        remove = await client.delete(f"{path}/{owner.id}")
        assert remove.status_code == 409
        assert remove.json()["code"] == "last_owner"


async def test_writes_against_soft_deleted_project_are_404(authed_client, db_session) -> None:
    owner = await create_user(db_session, "owner")
    workspace = await create_workspace(db_session, name="Deleted Writes")
    await add_workspace_member(db_session, workspace, owner, "owner")
    project = await create_project(db_session, workspace, name="Gone", key_prefix="GONE")
    await add_project_member(db_session, project, owner, "owner")
    project.deleted_at = utcnow()
    await db_session.commit()

    base = f"/api/v1/projects/{project.id}"
    async with authed_client(owner) as client:
        assert (await client.patch(base, json={"name": "Nope"})).status_code == 404
        assert (
            await client.post(f"{base}/statuses", json={"name": "X", "category": "todo"})
        ).status_code == 404
        assert (await client.post(f"{base}/boards", json={"name": "X"})).status_code == 404
        assert (
            await client.patch(f"{base}/members/{owner.id}", json={"role": "admin"})
        ).status_code == 404


async def test_duplicate_project_slug_at_flush_maps_to_409(
    authed_client, db_session, monkeypatch
) -> None:
    from app.services import projects as projects_service

    owner = await create_user(db_session, "owner")
    workspace = await create_workspace(db_session, name="Project Slugs")
    await add_workspace_member(db_session, workspace, owner, "owner")
    await create_project(db_session, workspace, name="Taken", key_prefix="AAAA", slug="taken")

    async def _not_taken(db, workspace_id: int, slug: str) -> bool:  # noqa: ANN001
        return False

    monkeypatch.setattr(projects_service, "project_slug_taken", _not_taken)
    async with authed_client(owner) as client:
        response = await client.post(
            f"/api/v1/workspaces/{workspace.id}/projects",
            json={"name": "Taken Again", "key_prefix": "BBBB", "slug": "taken"},
        )
        assert response.status_code == 409
        assert response.json()["code"] == "project_conflict"


async def test_project_scoped_routes_404_for_invisible_project(authed_client, db_session) -> None:
    owner = await create_user(db_session, "owner")
    outsider = await create_user(db_session, "outsider")
    workspace = await create_workspace(db_session, name="Invisible")
    await add_workspace_member(db_session, workspace, owner, "owner")
    project = await create_project(db_session, workspace, name="Hidden", key_prefix="HIDE")
    await add_project_member(db_session, project, owner, "owner")
    status = await create_status(db_session, project)
    await create_sequence(db_session, project)

    async with authed_client(outsider) as client:
        for suffix in ("", "/members", "/statuses", "/boards"):
            response = await client.get(f"/api/v1/projects/{project.id}{suffix}")
            assert response.status_code == 404, suffix
        deleted_status = await client.delete(f"/api/v1/projects/{project.id}/statuses/{status.id}")
        assert deleted_status.status_code == 404
