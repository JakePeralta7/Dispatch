"""Task comments: CRUD, visibility, author-only rules, derivation, activity."""

from __future__ import annotations

from sqlalchemy import select

from app.models import ActivityEvent, Comment
from tests.api_helpers import (
    add_project_member,
    add_workspace_member,
    create_seeded_project,
    create_user,
    create_workspace,
    error_fields,
)


def _doc(text: str) -> dict[str, object]:
    return {
        "root": {
            "type": "root",
            "children": [
                {
                    "type": "paragraph",
                    "children": [{"type": "text", "text": text}],
                }
            ],
        }
    }


async def _env(db_session, *, name: str = "Comments"):
    owner = await create_user(db_session, f"owner-{name.lower()}")
    member = await create_user(db_session, f"member-{name.lower()}")
    other = await create_user(db_session, f"other-{name.lower()}")
    viewer = await create_user(db_session, f"viewer-{name.lower()}")
    outsider = await create_user(db_session, f"outsider-{name.lower()}")
    workspace = await create_workspace(db_session, name=name)
    for user, role in ((owner, "owner"), (member, "member"), (other, "member"), (viewer, "viewer")):
        await add_workspace_member(db_session, workspace, user, role)
    project, _board, todo, _doing, _done = await create_seeded_project(
        db_session, workspace, name=f"{name} Project", key_prefix="CMT"
    )
    for user, role in ((owner, "owner"), (member, "member"), (other, "member"), (viewer, "viewer")):
        await add_project_member(db_session, project, user, role)
    return {
        "owner": owner,
        "member": member,
        "other": other,
        "viewer": viewer,
        "outsider": outsider,
        "workspace": workspace,
        "project": project,
        "todo": todo,
    }


async def _task(client, env, title: str = "Discussed task") -> dict:
    response = await client.post(
        f"/api/v1/projects/{env['project'].id}/tasks", json={"title": title}
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _post_comment(client, task_id: int, text: str):
    return await client.post(f"/api/v1/tasks/{task_id}/comments", json={"body_json": _doc(text)})


async def test_create_list_order_and_derived_text(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["member"]) as client:
        task = await _task(client, env)
        first = await _post_comment(client, task["id"], "First note")
        assert first.status_code == 201, first.text
        body = first.json()
        assert body["task_id"] == task["id"]
        assert body["author_id"] == env["member"].id
        assert body["author"]["username"] == env["member"].username
        assert body["body_text"] == "First note"
        assert body["body_json"] == _doc("First note")
        assert body["edited_at"] is None

        second = await _post_comment(client, task["id"], "Second note")
        assert second.status_code == 201

        listed = await client.get(f"/api/v1/tasks/{task['id']}/comments")
        assert listed.status_code == 200
        items = listed.json()["items"]
        assert [item["body_text"] for item in items] == ["First note", "Second note"]
        assert [item["id"] for item in items] == [body["id"], second.json()["id"]]

    # An empty editor (null body) derives to empty text rather than failing.
    async with authed_client(env["member"]) as client:
        empty = await client.post(f"/api/v1/tasks/{task['id']}/comments", json={"body_json": None})
        assert empty.status_code == 201, empty.text
        assert empty.json()["body_text"] == ""


async def test_visibility_viewer_reads_outsider_404(authed_client, db_session) -> None:
    env = await _env(db_session, name="Visibility")
    async with authed_client(env["member"]) as client:
        task = await _task(client, env)
        assert (await _post_comment(client, task["id"], "Hello")).status_code == 201

    async with authed_client(env["viewer"]) as client:
        listed = await client.get(f"/api/v1/tasks/{task['id']}/comments")
        assert listed.status_code == 200
        assert [item["body_text"] for item in listed.json()["items"]] == ["Hello"]
        assert (await _post_comment(client, task["id"], "Nope")).status_code == 403

    async with authed_client(env["outsider"]) as client:
        assert (await client.get(f"/api/v1/tasks/{task['id']}/comments")).status_code == 404
        assert (await _post_comment(client, task["id"], "Nope")).status_code == 404

    # Unknown task ids are indistinguishable from invisible ones.
    async with authed_client(env["owner"]) as client:
        assert (await client.get("/api/v1/tasks/999999/comments")).status_code == 404
        assert (await _post_comment(client, 999999, "Nope")).status_code == 404


async def test_malformed_body_is_422_invalid_editor_json(authed_client, db_session) -> None:
    env = await _env(db_session, name="Malformed")
    async with authed_client(env["member"]) as client:
        task = await _task(client, env)
        bad = await client.post(
            f"/api/v1/tasks/{task['id']}/comments",
            json={"body_json": {"nope": {"type": "root"}}},
        )
        assert bad.status_code == 422, bad.text
        assert bad.json()["code"] == "invalid_editor_json"
        assert "body_json" in error_fields(bad.json())

        created = await _post_comment(client, task["id"], "Editable")
        assert created.status_code == 201
        bad_patch = await client.patch(
            f"/api/v1/comments/{created.json()['id']}",
            json={"body_json": {"root": "not-an-object"}},
        )
        assert bad_patch.status_code == 422, bad_patch.text
        assert bad_patch.json()["code"] == "invalid_editor_json"


async def test_edit_is_author_only_and_stamps_edited_at(authed_client, db_session) -> None:
    env = await _env(db_session, name="Editing")
    async with authed_client(env["member"]) as client:
        task = await _task(client, env)
        created = (await _post_comment(client, task["id"], "Before")).json()

    async with authed_client(env["other"]) as client:
        denied = await client.patch(
            f"/api/v1/comments/{created['id']}", json={"body_json": _doc("Hijacked")}
        )
        assert denied.status_code == 403, denied.text

    async with authed_client(env["member"]) as client:
        edited = await client.patch(
            f"/api/v1/comments/{created['id']}", json={"body_json": _doc("After")}
        )
        assert edited.status_code == 200, edited.text
        body = edited.json()
        assert body["body_text"] == "After"
        assert body["body_json"] == _doc("After")
        assert body["edited_at"] is not None

        listed = await client.get(f"/api/v1/tasks/{task['id']}/comments")
        assert listed.json()["items"][0]["body_text"] == "After"

    # Even the workspace owner cannot edit somebody else's comment.
    async with authed_client(env["owner"]) as client:
        denied = await client.patch(
            f"/api/v1/comments/{created['id']}", json={"body_json": _doc("Owner edit")}
        )
        assert denied.status_code == 403


async def test_delete_is_author_only_soft_delete(authed_client, db_session) -> None:
    env = await _env(db_session, name="Deleting")
    async with authed_client(env["member"]) as client:
        task = await _task(client, env)
        mine = (await _post_comment(client, task["id"], "Mine")).json()
        theirs = (await _post_comment(client, task["id"], "Theirs")).json()

    async with authed_client(env["other"]) as client:
        denied = await client.delete(f"/api/v1/comments/{mine['id']}")
        assert denied.status_code == 403, denied.text

    async with authed_client(env["member"]) as client:
        assert (await client.delete(f"/api/v1/comments/{mine['id']}")).status_code == 204
        listed = await client.get(f"/api/v1/tasks/{task['id']}/comments")
        assert [item["id"] for item in listed.json()["items"]] == [theirs["id"]]
        # Soft-deleted rows stay in the table but are gone from the API.
        assert (await client.delete(f"/api/v1/comments/{mine['id']}")).status_code == 404
        assert (
            await client.patch(f"/api/v1/comments/{mine['id']}", json={"body_json": _doc("Zombie")})
        ).status_code == 404

    row = await db_session.get(Comment, mine["id"])
    assert row is not None and row.deleted_at is not None


async def test_missing_comment_and_deleted_task_are_404(authed_client, db_session) -> None:
    env = await _env(db_session, name="Missing")
    async with authed_client(env["member"]) as client:
        task = await _task(client, env)
        assert (
            await client.patch("/api/v1/comments/999999", json={"body_json": _doc("X")})
        ).status_code == 404
        assert (await client.delete("/api/v1/comments/999999")).status_code == 404

        created = (await _post_comment(client, task["id"], "Ephemeral")).json()
        assert (await client.delete(f"/api/v1/tasks/{task['id']}")).status_code == 204
        assert (await _post_comment(client, task["id"], "Too late")).status_code == 404
        assert (await client.get(f"/api/v1/tasks/{task['id']}/comments")).status_code == 404
        assert (
            await client.patch(
                f"/api/v1/comments/{created['id']}", json={"body_json": _doc("Too late")}
            )
        ).status_code == 404


async def test_activity_verbs_carry_comment_id_never_body(authed_client, db_session) -> None:
    env = await _env(db_session, name="Activity")
    async with authed_client(env["member"]) as client:
        task = await _task(client, env)
        created = (await _post_comment(client, task["id"], "Secret body one")).json()
        await client.patch(
            f"/api/v1/comments/{created['id']}", json={"body_json": _doc("Secret body two")}
        )
        await client.delete(f"/api/v1/comments/{created['id']}")

        activity = await client.get(f"/api/v1/tasks/{task['id']}/activity")
        assert activity.status_code == 200, activity.text
        comment_entries = [
            entry for entry in activity.json()["items"] if entry["verb"].startswith("comment.")
        ]
        assert [entry["verb"] for entry in comment_entries] == [
            "comment.added",
            "comment.edited",
            "comment.deleted",
        ]
        for entry in comment_entries:
            assert entry["changes"] == {"comment_id": created["id"]}
            assert "Secret" not in str(entry["changes"])
            assert entry["actor"]["id"] == env["member"].id

    rows = (
        await db_session.scalars(select(ActivityEvent).where(ActivityEvent.verb.like("comment.%")))
    ).all()
    assert len(rows) == 3
    assert all("Secret" not in str(row.changes) for row in rows)
