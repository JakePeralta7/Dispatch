"""Task comments: CRUD, visibility, author-only rules, derivation, activity."""

from __future__ import annotations

from sqlalchemy import select

from app.models import ActivityEvent, Comment, CommentMention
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


async def _reply(client, task_id: int, parent_id: int, text: str):
    return await client.post(
        f"/api/v1/tasks/{task_id}/comments",
        json={"body_json": _doc(text), "parent_comment_id": parent_id},
    )


async def test_replies_one_level_thread_and_cascade_delete(authed_client, db_session) -> None:
    env = await _env(db_session, name="Replies")
    async with authed_client(env["member"]) as client:
        task = await _task(client, env)
        other_task = await _task(client, env, "Other task")
        top = (await _post_comment(client, task["id"], "Top")).json()
        reply = await _reply(client, task["id"], top["id"], "Reply")
        assert reply.status_code == 201, reply.text
        assert reply.json()["parent_comment_id"] == top["id"]

        nested = await _reply(client, task["id"], reply.json()["id"], "Nested")
        assert nested.status_code == 422, nested.text
        assert nested.json()["code"] == "reply_depth"

        cross_task = await _reply(client, other_task["id"], top["id"], "Wrong task")
        assert cross_task.status_code == 422, cross_task.text
        assert cross_task.json()["code"] == "invalid_parent_comment"

        missing = await _reply(client, task["id"], 999999, "Ghost")
        assert missing.status_code == 422

        listed = await client.get(f"/api/v1/tasks/{task['id']}/comments")
        assert [
            (item["body_text"], item["parent_comment_id"]) for item in listed.json()["items"]
        ] == [
            ("Top", None),
            ("Reply", top["id"]),
        ]

        assert (await client.delete(f"/api/v1/comments/{top['id']}")).status_code == 204
        listed = await client.get(f"/api/v1/tasks/{task['id']}/comments")
        assert listed.json()["items"] == []

    stored = (await db_session.scalars(select(Comment).where(Comment.task_id == task["id"]))).all()
    assert {row.id for row in stored} == {top["id"], reply.json()["id"]}
    assert all(row.deleted_at is not None for row in stored)


async def test_reactions_aggregate_toggle_and_permissions(authed_client, db_session) -> None:
    env = await _env(db_session, name="Reactions")
    async with authed_client(env["member"]) as client:
        task = await _task(client, env)
        comment = (await _post_comment(client, task["id"], "React to me")).json()

    async with authed_client(env["other"]) as client:
        first = await client.post(
            f"/api/v1/comments/{comment['id']}/reactions", json={"emoji": "thumbsup"}
        )
        assert first.status_code == 201, first.text
        assert first.json() == {"emoji": "thumbsup", "count": 1, "reacted_by_me": True}
        again = await client.post(
            f"/api/v1/comments/{comment['id']}/reactions", json={"emoji": "thumbsup"}
        )
        assert again.json()["count"] == 1  # unique per user+emoji
        blank = await client.post(
            f"/api/v1/comments/{comment['id']}/reactions", json={"emoji": "   "}
        )
        assert blank.status_code == 422

    async with authed_client(env["member"]) as client:
        mine = await client.post(
            f"/api/v1/comments/{comment['id']}/reactions", json={"emoji": "thumbsup"}
        )
        assert mine.json() == {"emoji": "thumbsup", "count": 2, "reacted_by_me": True}
        listed = await client.get(f"/api/v1/tasks/{task['id']}/comments")
        assert listed.json()["items"][0]["reactions"] == [
            {"emoji": "thumbsup", "count": 2, "reacted_by_me": True}
        ]
        assert (
            await client.delete(f"/api/v1/comments/{comment['id']}/reactions/thumbsup")
        ).status_code == 204
        rerun = await client.delete(f"/api/v1/comments/{comment['id']}/reactions/thumbsup")
        assert rerun.status_code == 204  # absent is still 204
        listed = await client.get(f"/api/v1/tasks/{task['id']}/comments")
        assert listed.json()["items"][0]["reactions"] == [
            {"emoji": "thumbsup", "count": 1, "reacted_by_me": False}
        ]

    async with authed_client(env["viewer"]) as client:
        denied = await client.post(
            f"/api/v1/comments/{comment['id']}/reactions", json={"emoji": "thumbsup"}
        )
        assert denied.status_code == 403
    async with authed_client(env["outsider"]) as client:
        hidden = await client.post(
            f"/api/v1/comments/{comment['id']}/reactions", json={"emoji": "thumbsup"}
        )
        assert hidden.status_code == 404


async def test_resolve_unresolve_filter_and_activity(authed_client, db_session) -> None:
    env = await _env(db_session, name="Resolve")
    async with authed_client(env["member"]) as client:
        task = await _task(client, env)
        open_comment = (await _post_comment(client, task["id"], "Open thread")).json()
        reply = (await _reply(client, task["id"], open_comment["id"], "A reply")).json()
        other_comment = (await _post_comment(client, task["id"], "Other thread")).json()

        resolved = await client.post(f"/api/v1/comments/{open_comment['id']}/resolve")
        assert resolved.status_code == 200, resolved.text
        body = resolved.json()
        assert body["resolved_at"] is not None
        assert body["resolved_by_id"] == env["member"].id
        assert body["resolved_by"]["username"] == env["member"].username

        only_resolved = await client.get(
            f"/api/v1/tasks/{task['id']}/comments", params={"resolved": "true"}
        )
        assert {item["id"] for item in only_resolved.json()["items"]} == {
            open_comment["id"],
            reply["id"],
        }
        only_open = await client.get(
            f"/api/v1/tasks/{task['id']}/comments", params={"resolved": "false"}
        )
        assert {item["id"] for item in only_open.json()["items"]} == {other_comment["id"]}

        reply_resolve = await client.post(f"/api/v1/comments/{reply['id']}/resolve")
        assert reply_resolve.status_code == 422, reply_resolve.text
        assert reply_resolve.json()["code"] == "invalid_comment"

        reopened = await client.post(f"/api/v1/comments/{open_comment['id']}/unresolve")
        assert reopened.status_code == 200
        assert reopened.json()["resolved_at"] is None
        assert reopened.json()["resolved_by_id"] is None

        activity = await client.get(f"/api/v1/tasks/{task['id']}/activity")
        verbs = [entry["verb"] for entry in activity.json()["items"]]
        assert "comment.resolved" in verbs
        assert "comment.unresolved" in verbs

    async with authed_client(env["viewer"]) as client:
        denied = await client.post(f"/api/v1/comments/{open_comment['id']}/resolve")
        assert denied.status_code == 403
    async with authed_client(env["outsider"]) as client:
        hidden = await client.post(f"/api/v1/comments/{open_comment['id']}/resolve")
        assert hidden.status_code == 404


async def test_mentions_resolve_visible_members_and_reach_inbox(authed_client, db_session) -> None:
    env = await _env(db_session, name="Mentions")
    mention = f"@{env['other'].username}"
    hidden_mention = "@outsider-mentions"
    async with authed_client(env["member"]) as client:
        task = await _task(client, env)
        created = await _post_comment(client, task["id"], f"Ping {mention} and {hidden_mention}")
        assert created.status_code == 201, created.text
        comment_id = created.json()["id"]

    rows = (
        await db_session.scalars(
            select(CommentMention).where(CommentMention.comment_id == comment_id)
        )
    ).all()
    assert [row.user_id for row in rows] == [env["other"].id]

    async with authed_client(env["other"]) as client:
        inbox = await client.get("/api/v1/inbox")
        assert inbox.status_code == 200, inbox.text
        assert any(
            entry["task_id"] == task["id"] and entry["verb"] == "comment.mentioned"
            for entry in inbox.json()["items"]
        )
    async with authed_client(env["outsider"]) as client:
        inbox = await client.get("/api/v1/inbox")
        assert inbox.json()["items"] == []

    # Editing re-syncs mentions: the old mention stops notifying, the new one starts.
    async with authed_client(env["member"]) as client:
        edited = await client.patch(
            f"/api/v1/comments/{comment_id}",
            json={"body_json": _doc(f"Now ping @{env['viewer'].username}")},
        )
        assert edited.status_code == 200, edited.text
    rows = (
        await db_session.scalars(
            select(CommentMention).where(CommentMention.comment_id == comment_id)
        )
    ).all()
    assert [row.user_id for row in rows] == [env["viewer"].id]
    async with authed_client(env["viewer"]) as client:
        inbox = await client.get("/api/v1/inbox")
        assert any(entry["task_id"] == task["id"] for entry in inbox.json()["items"])


async def test_resolve_by_non_author_returns_the_real_author(authed_client, db_session) -> None:
    env = await _env(db_session, name="ResolveAuthor")
    async with authed_client(env["member"]) as client:
        task = await _task(client, env)
        comment = (await _post_comment(client, task["id"], "Written by member")).json()

    # Resolve is member+, not author-only: the response must keep the author.
    async with authed_client(env["other"]) as client:
        resolved = await client.post(f"/api/v1/comments/{comment['id']}/resolve")
        assert resolved.status_code == 200, resolved.text
        body = resolved.json()
        assert body["author_id"] == env["member"].id
        assert body["author"]["username"] == env["member"].username
        assert body["resolved_by_id"] == env["other"].id
        assert body["resolved_by"]["username"] == env["other"].username


async def test_mention_notification_is_scoped_to_new_mention_events(
    authed_client, db_session
) -> None:
    env = await _env(db_session, name="MentionScope")
    async with authed_client(env["member"]) as client:
        task = await _task(client, env)
        created = (await _post_comment(client, task["id"], "No ping yet")).json()

    async with authed_client(env["other"]) as client:
        assert (await client.get("/api/v1/inbox")).json()["items"] == []

    async with authed_client(env["member"]) as client:
        edited = await client.patch(
            f"/api/v1/comments/{created['id']}",
            json={"body_json": _doc(f"Ping @{env['other'].username}")},
        )
        assert edited.status_code == 200, edited.text

    async with authed_client(env["other"]) as client:
        entries = (await client.get("/api/v1/inbox")).json()["items"]
        # Only the mention event, never the comment's older added/edited rows.
        assert [entry["verb"] for entry in entries if entry["task_id"] == task["id"]] == [
            "comment.mentioned"
        ]

    # Keeping the same mention on a later edit does not notify again.
    async with authed_client(env["member"]) as client:
        again = await client.patch(
            f"/api/v1/comments/{created['id']}",
            json={"body_json": _doc(f"Still @{env['other'].username}")},
        )
        assert again.status_code == 200, again.text
    async with authed_client(env["other"]) as client:
        entries = (await client.get("/api/v1/inbox")).json()["items"]
        assert [entry["verb"] for entry in entries if entry["task_id"] == task["id"]] == [
            "comment.mentioned"
        ]


async def test_reaction_emoji_is_validated_and_normalized_on_add_and_remove(
    authed_client, db_session
) -> None:
    env = await _env(db_session, name="Emoji")
    async with authed_client(env["member"]) as client:
        task = await _task(client, env)
        comment = (await _post_comment(client, task["id"], "React")).json()
        with_slash = await client.post(
            f"/api/v1/comments/{comment['id']}/reactions", json={"emoji": "a/b"}
        )
        assert with_slash.status_code == 422, with_slash.text
        assert "emoji" in error_fields(with_slash.json())

        added = await client.post(
            f"/api/v1/comments/{comment['id']}/reactions", json={"emoji": "  ok  "}
        )
        assert added.status_code == 201, added.text
        assert added.json()["emoji"] == "ok"  # stripped on write

        # Remove normalizes the path segment the same way, so the row is found.
        removed = await client.delete(f"/api/v1/comments/{comment['id']}/reactions/%20ok%20")
        assert removed.status_code == 204, removed.text
        listed = await client.get(f"/api/v1/tasks/{task['id']}/comments")
        assert listed.json()["items"][0]["reactions"] == []


async def test_comment_thread_pagination(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        task = await _task(client, env)
        ids: list[int] = []
        for index in range(5):
            posted = await _post_comment(client, task["id"], f"Comment {index}")
            assert posted.status_code == 201, posted.text
            ids.append(posted.json()["id"])

        first = await client.get(f"/api/v1/tasks/{task['id']}/comments", params={"limit": 2})
        assert [row["id"] for row in first.json()["items"]] == ids[:2]
        second = await client.get(
            f"/api/v1/tasks/{task['id']}/comments", params={"limit": 2, "offset": 2}
        )
        assert [row["id"] for row in second.json()["items"]] == ids[2:4]
        rest = await client.get(
            f"/api/v1/tasks/{task['id']}/comments", params={"limit": 2, "offset": 4}
        )
        assert [row["id"] for row in rest.json()["items"]] == ids[4:]
        # Omitting limit keeps the pre-pagination full-thread behaviour.
        full = await client.get(f"/api/v1/tasks/{task['id']}/comments")
        assert [row["id"] for row in full.json()["items"]] == ids
        # A huge limit is clamped server-side, never rejected.
        clamped = await client.get(f"/api/v1/tasks/{task['id']}/comments", params={"limit": 10000})
        assert clamped.status_code == 200
        assert len(clamped.json()["items"]) == 5
