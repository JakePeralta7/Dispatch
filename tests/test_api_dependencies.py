"""Dependencies (finish-to-start blocks) and milestones end to end."""

from __future__ import annotations

import asyncio

from app.errors import AppError
from app.models import TaskRelation
from app.schemas.tasks import RelationCreate
from app.services import tasks as task_service
from tests.api_helpers import (
    add_project_member,
    add_workspace_member,
    create_seeded_project,
    create_user,
    create_workspace,
    error_identity,
)


async def _env(db_session):
    owner = await create_user(db_session, "dep-owner")
    member = await create_user(db_session, "dep-member")
    viewer = await create_user(db_session, "dep-viewer")
    outsider = await create_user(db_session, "dep-outsider")
    workspace = await create_workspace(db_session, name="Dependencies")
    for user, role in ((owner, "admin"), (member, "member"), (viewer, "viewer")):
        await add_workspace_member(db_session, workspace, user, role)
    project, board, todo, doing, done = await create_seeded_project(
        db_session, workspace, name="Dependencies", key_prefix="DEP"
    )
    for user, role in ((owner, "admin"), (member, "member"), (viewer, "viewer")):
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


async def _create(client, env, title, **fields):
    fields.setdefault("title", title)
    response = await client.post(f"/api/v1/projects/{env['project'].id}/tasks", json=fields)
    assert response.status_code == 201, response.text
    return response.json()


async def _block(client, blocker, blocked, relation="blocks"):
    return await client.post(
        f"/api/v1/tasks/{blocker['id']}/relations",
        json={"related_task_id": blocked["id"], "relation": relation},
    )


async def _complete(client, task, status_id):
    detail = (await client.get(f"/api/v1/tasks/{task['id']}")).json()
    response = await client.patch(
        f"/api/v1/tasks/{task['id']}",
        json={"status_id": status_id, "version": detail["version"]},
    )
    assert response.status_code == 200, response.text
    return response.json()


async def test_blocks_relation_derives_blocked_state(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        blocker = await _create(client, env, "Blocker")
        blocked = await _create(client, env, "Blocked")
        response = await _block(client, blocker, blocked)
        assert response.status_code == 201, response.text
        assert response.json()["direction"] == "blocks"

        detail = (await client.get(f"/api/v1/tasks/{blocked['id']}")).json()
        assert detail["is_blocked"] is True
        assert detail["blocked_by_count"] == 1
        assert detail["blocks_count"] == 0
        assert [r["direction"] for r in detail["relations"]] == ["blocked_by"]

        inverse = (await client.get(f"/api/v1/tasks/{blocker['id']}")).json()
        assert inverse["is_blocked"] is False
        assert inverse["blocks_count"] == 1

        listed = (await client.get(f"/api/v1/projects/{env['project'].id}/tasks")).json()["items"]
        by_id = {item["id"]: item for item in listed}
        assert by_id[blocked["id"]]["is_blocked"] is True
        assert by_id[blocker["id"]]["is_blocked"] is False
        # The timeline reads the edges themselves, not just the counts.
        assert by_id[blocked["id"]]["blocked_by_task_ids"] == [blocker["id"]]
        assert by_id[blocked["id"]]["blocks_task_ids"] == []
        assert by_id[blocker["id"]]["blocked_by_task_ids"] == []
        assert by_id[blocker["id"]]["blocks_task_ids"] == [blocked["id"]]

        await _complete(client, blocker, env["done"].id)
        after = (await client.get(f"/api/v1/tasks/{blocked['id']}")).json()
        assert after["is_blocked"] is False
        assert after["blocked_by_count"] == 1
        assert after["blocked_by_task_ids"] == [blocker["id"]]


async def test_dependency_cycles_are_rejected(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        first = await _create(client, env, "First")
        second = await _create(client, env, "Second")
        third = await _create(client, env, "Third")
        assert (await _block(client, first, second)).status_code == 201
        cycle = await _block(client, second, first)
        assert cycle.status_code == 409
        assert cycle.json()["code"] == "dependency_cycle"
        assert (await _block(client, first, third)).status_code == 201
        assert (await _block(client, third, second)).status_code == 201
        long_cycle = await _block(client, second, first)
        assert long_cycle.status_code == 409
        assert long_cycle.json()["code"] == "dependency_cycle"
        # Self-links stay a validation error, and the informational
        # ``related`` kind is still symmetric and cycle-free by meaning.
        assert (await _block(client, first, first)).status_code == 422
        other = await _create(client, env, "Other")
        assert (await _block(client, first, other, "related")).status_code == 201
        assert (await _block(client, other, first, "related")).status_code == 409


async def test_cross_project_targets_are_uniformly_rejected(authed_client, db_session) -> None:
    env = await _env(db_session)
    hidden_project, _board, hidden_todo, _doing, _done = await create_seeded_project(
        db_session, env["workspace"], name="Hidden", key_prefix="HID"
    )
    async with authed_client(env["owner"]) as client:
        source = await _create(client, env, "Source")
        hidden_task = await _create(
            client, {**env, "project": hidden_project}, "Hidden task", status_id=hidden_todo.id
        )
        visible_response = await _block(client, source, hidden_task)
        assert visible_response.status_code == 422
        assert visible_response.json()["code"] == "invalid_related_task"

    # A caller who cannot see the other project gets the same body: the id
    # never confirms that the project or task exists.
    async with authed_client(env["member"]) as client:
        source = (await client.get(f"/api/v1/projects/{env['project'].id}/tasks")).json()["items"][
            0
        ]
        invisible_response = await _block(client, source, hidden_task)
        assert invisible_response.status_code == 422
        assert error_identity(invisible_response.json()) == error_identity(visible_response.json())
    relations = (await db_session.execute(TaskRelation.__table__.select())).all()
    assert relations == []


async def test_blocked_transition_policy_off_warn_block(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        blocker = await _create(client, env, "Blocker")
        blocked = await _create(client, env, "Blocked")
        assert (await _block(client, blocker, blocked)).status_code == 201

        # Default policy is warn: a 409 warning until explicitly acknowledged.
        current = (await client.get(f"/api/v1/tasks/{blocked['id']}")).json()
        warned = await client.patch(
            f"/api/v1/tasks/{blocked['id']}",
            json={"status_id": env["doing"].id, "version": current["version"]},
        )
        assert warned.status_code == 409
        assert warned.json()["code"] == "task_blocked_warning"
        assert warned.json()["errors"][0]["field"] == "blocked_by"
        acknowledged = await client.patch(
            f"/api/v1/tasks/{blocked['id']}",
            json={
                "status_id": env["doing"].id,
                "version": current["version"],
                "acknowledge_blockers": True,
            },
        )
        assert acknowledged.status_code == 200, acknowledged.text

        # Back to todo, then a hard block policy refuses even with ack.
        back = await client.patch(
            f"/api/v1/tasks/{blocked['id']}",
            json={"status_id": env["todo"].id, "version": acknowledged.json()["version"]},
        )
        assert back.status_code == 200
        project = (await client.get(f"/api/v1/projects/{env['project'].id}")).json()
        assert project["dependency_enforcement"] == "warn"
        policy = await client.patch(
            f"/api/v1/projects/{env['project'].id}", json={"dependency_enforcement": "block"}
        )
        assert policy.status_code == 200
        assert policy.json()["dependency_enforcement"] == "block"
        hard = await client.post(
            f"/api/v1/tasks/{blocked['id']}/move",
            json={
                "status_id": env["doing"].id,
                "version": back.json()["version"],
                "acknowledge_blockers": True,
            },
        )
        assert hard.status_code == 409
        assert hard.json()["code"] == "task_blocked"

        # off: the same move succeeds untouched.
        assert (
            await client.patch(
                f"/api/v1/projects/{env['project'].id}",
                json={"dependency_enforcement": "off"},
            )
        ).status_code == 200
        free = await client.post(
            f"/api/v1/tasks/{blocked['id']}/move",
            json={"status_id": env["doing"].id, "version": back.json()["version"]},
        )
        assert free.status_code == 200, free.text


async def test_unblocked_activity_reaches_the_inbox_once(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        first = await _create(client, env, "First blocker")
        second = await _create(client, env, "Second blocker")
        blocked = await _create(client, env, "Blocked", assignee_id=env["member"].id)
        assert (await _block(client, first, blocked)).status_code == 201
        assert (await _block(client, second, blocked)).status_code == 201
        await _complete(client, first, env["done"].id)
        activity = (await client.get(f"/api/v1/tasks/{blocked['id']}/activity")).json()["items"]
        assert [entry["verb"] for entry in activity].count("task.unblocked") == 0
        await _complete(client, second, env["done"].id)
        activity = (await client.get(f"/api/v1/tasks/{blocked['id']}/activity")).json()["items"]
        assert [entry["verb"] for entry in activity].count("task.unblocked") == 1

    async with authed_client(env["member"]) as client:
        inbox = (await client.get("/api/v1/inbox")).json()["items"]
        unblocked = [entry for entry in inbox if entry["verb"] == "task.unblocked"]
        assert [entry["task_id"] for entry in unblocked] == [blocked["id"]]
        assert unblocked[0]["changes"] is None


async def test_removing_a_blocker_notifies(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        blocker = await _create(client, env, "Blocker")
        blocked = await _create(client, env, "Blocked")
        relation = (await _block(client, blocker, blocked)).json()
        response = await client.delete(f"/api/v1/tasks/{blocked['id']}/relations/{relation['id']}")
        assert response.status_code == 204
        activity = (await client.get(f"/api/v1/tasks/{blocked['id']}/activity")).json()["items"]
        verbs = [entry["verb"] for entry in activity]
        assert "task.relation_removed" in verbs
        assert "task.unblocked" in verbs


async def test_milestone_crud_filter_and_export(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        missing_date = await client.post(
            f"/api/v1/projects/{env['project'].id}/tasks",
            json={"title": "No date", "is_milestone": True},
        )
        assert missing_date.status_code == 422
        assert missing_date.json()["code"] == "milestone_due_date_required"

        milestone = await _create(client, env, "Launch", is_milestone=True, due_date="2026-12-31")
        assert milestone["is_milestone"] is True
        regular = await _create(client, env, "Regular")

        cleared = await client.patch(
            f"/api/v1/tasks/{milestone['id']}",
            json={"due_date": None, "version": milestone["version"]},
        )
        assert cleared.status_code == 422
        assert cleared.json()["code"] == "milestone_due_date_required"

        demoted = await client.patch(
            f"/api/v1/tasks/{milestone['id']}",
            json={"is_milestone": False, "version": milestone["version"]},
        )
        assert demoted.status_code == 200
        assert demoted.json()["is_milestone"] is False
        assert (
            await client.patch(
                f"/api/v1/tasks/{milestone['id']}",
                json={"due_date": None, "version": demoted.json()["version"]},
            )
        ).status_code == 200

        promoted = await client.patch(
            f"/api/v1/tasks/{regular['id']}",
            json={
                "is_milestone": True,
                "due_date": "2027-01-15",
                "version": regular["version"],
            },
        )
        assert promoted.status_code == 200
        assert promoted.json()["is_milestone"] is True

        filtered = (
            await client.get(f"/api/v1/projects/{env['project'].id}/tasks?is_milestone=true")
        ).json()["items"]
        assert [item["id"] for item in filtered] == [regular["id"]]
        board = (
            await client.get(
                f"/api/v1/projects/{env['project'].id}/boards/{env['board'].id}/columns"
            )
        ).json()
        cards = {item["id"]: item for column in board["columns"] for item in column["tasks"]}
        assert cards[regular["id"]]["is_milestone"] is True

        archive = (await client.get(f"/api/v1/projects/{env['project'].id}/export")).json()
        exported = {item["id"]: item for item in archive["tasks"]}
        assert exported[regular["id"]]["is_milestone"] is True
        assert exported[milestone["id"]]["is_milestone"] is False
        assert archive["project"]["dependency_enforcement"] == "warn"


async def test_deleting_a_done_blocker_does_not_notify(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        blocker = await _create(client, env, "Already done")
        blocked = await _create(client, env, "Blocked")
        await _complete(client, blocker, env["done"].id)
        # A done blocker never blocked anything; the later delete must stay
        # silent instead of emitting a spurious unblock notice.
        assert (await _block(client, blocker, blocked)).status_code == 201
        assert (await client.delete(f"/api/v1/tasks/{blocker['id']}")).status_code == 204
        activity = (await client.get(f"/api/v1/tasks/{blocked['id']}/activity")).json()["items"]
        assert [entry["verb"] for entry in activity].count("task.unblocked") == 0


async def test_duplicate_keeps_the_milestone_flag(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        milestone = await _create(client, env, "Launch", is_milestone=True, due_date="2026-12-31")
        copied = await client.post(f"/api/v1/tasks/{milestone['id']}/duplicate")
        assert copied.status_code == 201, copied.text
        assert copied.json()["is_milestone"] is True
        assert copied.json()["due_date"] == "2026-12-31"


async def test_cycle_check_ignores_soft_deleted_tasks(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        first = await _create(client, env, "First")
        middle = await _create(client, env, "Middle")
        last = await _create(client, env, "Last")
        assert (await _block(client, first, middle)).status_code == 201
        assert (await _block(client, middle, last)).status_code == 201
        assert (await client.delete(f"/api/v1/tasks/{middle['id']}")).status_code == 204
        # first -> middle -> last is not a live path any more, so the reverse
        # edge last -> first is not a cycle.
        allowed = await _block(client, last, first)
        assert allowed.status_code == 201, allowed.text


async def test_reciprocal_concurrent_blocks_serialise(
    authed_client, db_session, session_factory
) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        first = await _create(client, env, "First")
        second = await _create(client, env, "Second")

    async def link(session, task_id: int, related_id: int):
        return await task_service.create_relation(
            session,
            env["owner"],
            task_id,
            RelationCreate(related_task_id=related_id, relation="blocks"),
        )

    async with session_factory() as left, session_factory() as right:
        results = await asyncio.gather(
            link(left, first["id"], second["id"]),
            link(right, second["id"], first["id"]),
            return_exceptions=True,
        )
    failures = [item for item in results if isinstance(item, AppError)]
    succeeded = [item for item in results if not isinstance(item, BaseException)]
    assert len(succeeded) == 1, results
    assert len(failures) == 1, results
    assert failures[0].code == "dependency_cycle"
    rows = (await db_session.execute(TaskRelation.__table__.select())).all()
    assert len(rows) == 1
