"""Status and board APIs: ordering, defaults, in-use protection, visibility."""

from __future__ import annotations

from app.models import Workspace, utcnow
from tests.api_helpers import (
    add_project_member,
    add_workspace_member,
    create_project,
    create_status,
    create_task,
    create_user,
    create_workspace,
)


async def _workspace_for(db_session, project):
    workspace = await db_session.get(Workspace, project.workspace_id)
    assert workspace is not None
    return workspace


async def _project_with_roles(db_session, *, name: str = "Statuses"):
    owner = await create_user(db_session, f"owner-{name.lower()}")
    admin = await create_user(db_session, f"admin-{name.lower()}")
    member = await create_user(db_session, f"member-{name.lower()}")
    viewer = await create_user(db_session, f"viewer-{name.lower()}")
    outsider = await create_user(db_session, f"outsider-{name.lower()}")
    workspace = await create_workspace(db_session, name=name)
    for user, role in (
        (owner, "owner"),
        (admin, "member"),
        (member, "member"),
        (viewer, "member"),
    ):
        await add_workspace_member(db_session, workspace, user, role)
    project = await create_project(
        db_session, workspace, name=f"{name} Project", key_prefix=name[:2].upper()
    )
    for user, role in (
        (owner, "owner"),
        (admin, "admin"),
        (member, "member"),
        (viewer, "viewer"),
    ):
        await add_project_member(db_session, project, user, role)
    todo = await create_status(db_session, project, name="Todo", category="todo", is_default=True)
    doing = await create_status(db_session, project, name="In Progress", category="in_progress")
    done = await create_status(db_session, project, name="Done", category="done")
    return owner, admin, member, viewer, outsider, project, todo, doing, done


async def test_status_reads_and_appended_creation(authed_client, db_session) -> None:
    (
        owner,
        admin,
        member,
        viewer,
        outsider,
        project,
        _todo,
        _doing,
        _done,
    ) = await _project_with_roles(db_session, name="Statuses")
    path = f"/api/v1/projects/{project.id}/statuses"
    async with authed_client(outsider) as client:
        assert (await client.get(path)).status_code == 404
    async with authed_client(viewer) as client:
        listed = await client.get(path)
        assert listed.status_code == 200
        assert [item["name"] for item in listed.json()["items"]] == [
            "Todo",
            "In Progress",
            "Done",
        ]
        assert (await client.post(path, json={"name": "X", "category": "todo"})).status_code == 403
    async with authed_client(member) as client:
        assert (await client.post(path, json={"name": "X", "category": "todo"})).status_code == 403
    async with authed_client(admin) as client:
        created = await client.post(
            path,
            json={"name": "Review", "category": "in_progress", "color": "#123456", "wip_limit": 2},
        )
        assert created.status_code == 201
        body = created.json()
        assert body["name"] == "Review"
        assert body["category"] == "in_progress"
        assert body["wip_limit"] == 2
        listed = await client.get(path)
        assert listed.json()["items"][-1]["id"] == body["id"]

        missing_category = await client.post(path, json={"name": "No Category"})
        assert missing_category.status_code == 422

        defaulted = await client.post(
            path, json={"name": "Default", "category": "todo", "is_default": True}
        )
        assert defaulted.status_code == 201
        statuses = (await client.get(path)).json()["items"]
        assert [item["name"] for item in statuses if item["is_default"]] == ["Default"]


async def test_status_patch_fields_and_reordering(authed_client, db_session) -> None:
    owner, admin, member, viewer, _outsider, project, todo, doing, done = await _project_with_roles(
        db_session, name="Reorder"
    )
    path = f"/api/v1/projects/{project.id}/statuses"
    async with authed_client(viewer) as client:
        assert (await client.patch(f"{path}/{todo.id}", json={"name": "No"})).status_code == 403
    async with authed_client(_outsider) as client:
        assert (await client.patch(f"{path}/{todo.id}", json={"name": "No"})).status_code == 404
    async with authed_client(member) as client:
        assert (await client.patch(f"{path}/{todo.id}", json={"name": "No"})).status_code == 403
    async with authed_client(admin) as client:
        changed = await client.patch(
            f"{path}/{todo.id}",
            json={"name": "Backlog", "color": "#abcdef", "wip_limit": 5, "category": "in_progress"},
        )
        assert changed.status_code == 200
        assert changed.json()["name"] == "Backlog"
        assert changed.json()["color"] == "#abcdef"
        assert changed.json()["wip_limit"] == 5
        assert changed.json()["category"] == "in_progress"

        head = await client.patch(f"{path}/{done.id}", json={"after_status_id": None})
        assert head.status_code == 200
        names = [item["name"] for item in (await client.get(path)).json()["items"]]
        assert names[0] == "Done"

        tail = await client.patch(f"{path}/{done.id}", json={"before_status_id": None})
        assert tail.status_code == 200
        names = [item["name"] for item in (await client.get(path)).json()["items"]]
        assert names[-1] == "Done"

        between = await client.patch(
            f"{path}/{todo.id}",
            json={"after_status_id": doing.id, "before_status_id": done.id},
        )
        assert between.status_code == 200
        names = [item["name"] for item in (await client.get(path)).json()["items"]]
        assert names == ["In Progress", "Backlog", "Done"]

        ambiguous = await client.patch(
            f"{path}/{todo.id}",
            json={"after_status_id": doing.id, "before_status_id": None},
        )
        assert ambiguous.status_code == 422
        assert ambiguous.json()["code"] == "invalid_position"

        self_anchor = await client.patch(f"{path}/{todo.id}", json={"after_status_id": todo.id})
        assert self_anchor.status_code == 422
        assert self_anchor.json()["code"] == "invalid_position"

        defaulted = await client.patch(f"{path}/{doing.id}", json={"is_default": True})
        assert defaulted.status_code == 200
        statuses = (await client.get(path)).json()["items"]
        assert [item["name"] for item in statuses if item["is_default"]] == ["In Progress"]

    other_project = await create_project(
        db_session,
        await _workspace_for(db_session, project),
        name="Other",
        key_prefix="OTHER",
    )
    other_status = await create_status(db_session, other_project)
    async with authed_client(admin) as client:
        invalid_anchor = await client.patch(
            f"{path}/{todo.id}", json={"after_status_id": other_status.id}
        )
        assert invalid_anchor.status_code == 422
        assert invalid_anchor.json()["code"] == "invalid_position"


async def test_status_delete_blocks_for_any_task_tombstones_included(
    authed_client, db_session
) -> None:
    (
        owner,
        admin,
        member,
        viewer,
        outsider,
        project,
        _todo,
        _doing,
        done,
    ) = await _project_with_roles(db_session, name="Deletes")
    path = f"/api/v1/projects/{project.id}/statuses"
    task = await create_task(db_session, project, done, owner)

    async with authed_client(viewer) as client:
        assert (await client.delete(f"{path}/{done.id}")).status_code == 403
    async with authed_client(member) as client:
        assert (await client.delete(f"{path}/{done.id}")).status_code == 403
    async with authed_client(outsider) as client:
        assert (await client.delete(f"{path}/{done.id}")).status_code == 404
    async with authed_client(admin) as client:
        blocked = await client.delete(f"{path}/{done.id}")
        assert blocked.status_code == 409
        assert blocked.json()["code"] == "status_in_use"

        task.deleted_at = utcnow()
        await db_session.commit()
        # Soft-deleted tasks still pin their status through the FK, so deleting
        # the status stays blocked rather than rewriting deleted history.
        still_blocked = await client.delete(f"{path}/{done.id}")
        assert still_blocked.status_code == 409
        assert still_blocked.json()["code"] == "status_in_use"

        unused = await create_status(db_session, project, name="Unused", category="todo")
        deleted = await client.delete(f"{path}/{unused.id}")
        assert deleted.status_code == 204
        remaining = [item["id"] for item in (await client.get(path)).json()["items"]]
        assert unused.id not in remaining


async def test_status_default_and_last_invariants(authed_client, db_session) -> None:
    (
        _owner,
        admin,
        _member,
        _viewer,
        _outsider,
        project,
        todo,
        doing,
        done,
    ) = await _project_with_roles(db_session, name="Status Defaults")
    path = f"/api/v1/projects/{project.id}/statuses"
    async with authed_client(admin) as client:
        unset_default = await client.patch(f"{path}/{todo.id}", json={"is_default": False})
        assert unset_default.status_code == 422
        assert unset_default.json()["code"] == "default_required"

        deleted = await client.delete(f"{path}/{todo.id}")
        assert deleted.status_code == 204
        statuses = (await client.get(path)).json()["items"]
        assert [item["name"] for item in statuses] == ["In Progress", "Done"]
        assert [item["name"] for item in statuses if item["is_default"]] == ["In Progress"]

        assert (await client.delete(f"{path}/{done.id}")).status_code == 204
        last = await client.delete(f"{path}/{doing.id}")
        assert last.status_code == 409
        assert last.json()["code"] == "last_status"


async def test_boards_default_and_rename(authed_client, db_session) -> None:
    owner, admin, member, viewer, outsider, project, *_rest = await _project_with_roles(
        db_session, name="Boards"
    )
    path = f"/api/v1/projects/{project.id}/boards"
    async with authed_client(outsider) as client:
        assert (await client.get(path)).status_code == 404
    async with authed_client(viewer) as client:
        empty = await client.get(path)
        assert empty.status_code == 200
        assert empty.json()["items"] == []
        assert (await client.post(path, json={"name": "No"})).status_code == 403
    async with authed_client(member) as client:
        assert (await client.post(path, json={"name": "No"})).status_code == 403
    async with authed_client(admin) as client:
        first = await client.post(path, json={"name": "Main"})
        assert first.status_code == 201
        assert first.json()["is_default"] is True
        second = await client.post(path, json={"name": "Secondary"})
        assert second.status_code == 201
        assert second.json()["is_default"] is False

        promoted = await client.patch(f"{path}/{second.json()['id']}", json={"is_default": True})
        assert promoted.status_code == 200
        boards = (await client.get(path)).json()["items"]
        assert [board["name"] for board in boards] == ["Secondary", "Main"]
        assert [board["is_default"] for board in boards] == [True, False]

        renamed = await client.patch(f"{path}/{first.json()['id']}", json={"name": "Renamed"})
        assert renamed.status_code == 200
        assert renamed.json()["name"] == "Renamed"

        other_project = await create_project(
            db_session, await _workspace_for(db_session, project), name="Other", key_prefix="BOARD"
        )
        wrong_project = await client.patch(
            f"/api/v1/projects/{other_project.id}/boards/{first.json()['id']}",
            json={"name": "Nope"},
        )
        assert wrong_project.status_code == 404
    async with authed_client(viewer) as client:
        assert (
            await client.patch(f"{path}/{first.json()['id']}", json={"name": "No"})
        ).status_code == 403
    async with authed_client(outsider) as client:
        assert (
            await client.patch(f"{path}/{first.json()['id']}", json={"name": "No"})
        ).status_code == 404
        assert (await client.delete(f"{path}/{first.json()['id']}")).status_code == 404


async def test_board_default_and_last_invariants(authed_client, db_session) -> None:
    _owner, admin, _member, _viewer, _outsider, project, *_rest = await _project_with_roles(
        db_session, name="Board Defaults"
    )
    path = f"/api/v1/projects/{project.id}/boards"
    async with authed_client(admin) as client:
        first = await client.post(path, json={"name": "First"})
        second = await client.post(path, json={"name": "Second"})
        third = await client.post(path, json={"name": "Third"})
        assert first.json()["is_default"] is True

        unset_default = await client.patch(
            f"{path}/{first.json()['id']}", json={"is_default": False}
        )
        assert unset_default.status_code == 422
        assert unset_default.json()["code"] == "default_required"

        # Deleting the default promotes the earliest-created survivor.
        assert (await client.delete(f"{path}/{first.json()['id']}")).status_code == 204
        boards = (await client.get(path)).json()["items"]
        assert [board["name"] for board in boards] == ["Second", "Third"]
        assert [board["name"] for board in boards if board["is_default"]] == ["Second"]

        # Deleting a non-default board leaves the default alone.
        assert (await client.delete(f"{path}/{third.json()['id']}")).status_code == 204
        boards = (await client.get(path)).json()["items"]
        assert [board["name"] for board in boards if board["is_default"]] == ["Second"]

        last = await client.delete(f"{path}/{second.json()['id']}")
        assert last.status_code == 409
        assert last.json()["code"] == "last_board"


async def test_status_belongs_to_project(authed_client, db_session) -> None:
    (
        owner,
        admin,
        _member,
        _viewer,
        _outsider,
        project,
        _todo,
        _doing,
        _done,
    ) = await _project_with_roles(db_session, name="Ownership")
    other_project = await create_project(
        db_session, await _workspace_for(db_session, project), name="Other", key_prefix="OWN"
    )
    other_status = await create_status(db_session, other_project)

    async with authed_client(admin) as client:
        response = await client.patch(
            f"/api/v1/projects/{project.id}/statuses/{other_status.id}",
            json={"name": "Nope"},
        )
        assert response.status_code == 404
        response = await client.delete(f"/api/v1/projects/{project.id}/statuses/{other_status.id}")
        assert response.status_code == 404
