"""Status and board APIs: ordering, defaults, in-use protection, visibility."""

from __future__ import annotations

import asyncio

from sqlalchemy import func, select, text, update

from app.models import Board, Task, TaskStatus, Workspace, utcnow
from app.ordering import initial_key
from tests.api_helpers import (
    add_project_member,
    add_workspace_member,
    create_board,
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


async def test_status_category_change_resyncs_completed_at(authed_client, db_session) -> None:
    owner, admin, _m, _v, _o, project, todo, _doing, _done = await _project_with_roles(
        db_session, name="CatSync"
    )
    top = await create_task(db_session, project, todo, owner, title="Top")
    subtask = Task(
        project_id=project.id,
        workspace_id=project.workspace_id,
        status_id=todo.id,
        parent_task_id=top.id,
        task_number=900,
        title="Sub",
        creator_id=owner.id,
        position_key=initial_key(),
    )
    deleted = await create_task(db_session, project, todo, owner, number=901, deleted=True)
    db_session.add(subtask)
    await db_session.commit()

    path = f"/api/v1/projects/{project.id}/statuses/{todo.id}"
    async with authed_client(admin) as client:
        done = await client.patch(path, json={"category": "done"})
        assert done.status_code == 200, done.text
        assert done.json()["category"] == "done"
    for task in (top, subtask, deleted):
        await db_session.refresh(task)
    assert top.completed_at is not None
    assert subtask.completed_at is not None
    assert deleted.completed_at is None

    async with authed_client(admin) as client:
        back = await client.patch(path, json={"category": "todo"})
        assert back.status_code == 200, back.text
    for task in (top, subtask):
        await db_session.refresh(task)
    assert top.completed_at is None
    assert subtask.completed_at is None


async def _wait_for_lock_wait(session_factory) -> None:
    while True:
        async with session_factory() as probe:
            waiting = await probe.scalar(text("SELECT count(*) FROM pg_locks WHERE NOT granted"))
        if waiting:
            return
        await asyncio.sleep(0)


async def test_concurrent_default_creates_leave_exactly_one_default(
    authed_client, db_session, session_factory
) -> None:
    _owner, admin, _m, _v, _o, project, _todo, _doing, _done = await _project_with_roles(
        db_session, name="RaceDefault"
    )
    await create_board(db_session, project, name="First Board", is_default=True)

    # Status race: the holder session performs a concurrent default-status
    # create (collection locked, defaults cleared, new default inserted,
    # uncommitted) while the endpoint create queues behind the lock.
    async with session_factory() as holder:
        locked = (
            await holder.scalars(
                select(TaskStatus)
                .where(TaskStatus.project_id == project.id)
                .order_by(TaskStatus.position_key)
                .with_for_update()
            )
        ).all()
        assert locked
        await holder.execute(
            update(TaskStatus).where(TaskStatus.project_id == project.id).values(is_default=False)
        )
        holder.add(
            TaskStatus(
                project_id=project.id,
                name="Holder Default",
                category="todo",
                position_key="zzzz-holder",
                is_default=True,
            )
        )
        await holder.flush()
        async with authed_client(admin) as client:
            pending = asyncio.create_task(
                client.post(
                    f"/api/v1/projects/{project.id}/statuses",
                    json={"name": "Endpoint Default", "category": "todo", "is_default": True},
                )
            )
            await asyncio.wait_for(_wait_for_lock_wait(session_factory), timeout=15)
            await holder.commit()
            response = await asyncio.wait_for(pending, timeout=15)
            assert response.status_code == 201, response.text
            statuses = (await client.get(f"/api/v1/projects/{project.id}/statuses")).json()["items"]
            assert [s["name"] for s in statuses if s["is_default"]] == ["Endpoint Default"]
        count = await db_session.scalar(
            select(func.count(TaskStatus.id)).where(
                TaskStatus.project_id == project.id, TaskStatus.is_default.is_(True)
            )
        )
        assert count == 1

    # Board race, same interleaving.
    async with session_factory() as holder:
        locked_boards = (
            await holder.scalars(
                select(Board)
                .where(Board.project_id == project.id)
                .order_by(Board.created_at, Board.id)
                .with_for_update()
            )
        ).all()
        assert locked_boards
        await holder.execute(
            update(Board).where(Board.project_id == project.id).values(is_default=False)
        )
        holder.add(Board(project_id=project.id, name="Holder Board", is_default=True))
        await holder.flush()
        async with authed_client(admin) as client:
            pending = asyncio.create_task(
                client.post(
                    f"/api/v1/projects/{project.id}/boards",
                    json={"name": "Endpoint Board", "is_default": True},
                )
            )
            await asyncio.wait_for(_wait_for_lock_wait(session_factory), timeout=15)
            await holder.commit()
            response = await asyncio.wait_for(pending, timeout=15)
            assert response.status_code == 201, response.text
            boards = (await client.get(f"/api/v1/projects/{project.id}/boards")).json()["items"]
            assert [b["name"] for b in boards if b["is_default"]] == ["Endpoint Board"]


async def test_board_and_status_lists_paginate(authed_client, db_session) -> None:
    (
        owner,
        _admin,
        _member,
        _viewer,
        _outsider,
        project,
        _todo,
        _doing,
        _done,
    ) = await _project_with_roles(db_session, name="Paging")
    for index in range(3):
        await create_board(db_session, project, name=f"Extra {index}")

    async with authed_client(owner) as client:
        statuses = await client.get(f"/api/v1/projects/{project.id}/statuses")
        assert len(statuses.json()["items"]) == 3
        statuses_page = await client.get(
            f"/api/v1/projects/{project.id}/statuses", params={"limit": 2, "offset": 1}
        )
        assert len(statuses_page.json()["items"]) == 2

        boards = await client.get(f"/api/v1/projects/{project.id}/boards")
        assert len(boards.json()["items"]) == 3
        boards_page = await client.get(f"/api/v1/projects/{project.id}/boards", params={"limit": 2})
        assert len(boards_page.json()["items"]) == 2
