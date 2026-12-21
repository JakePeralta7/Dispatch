"""Project overview and status updates (EAB-98): content, history, authz.

Covers the overview brief/key-facts contract (server-derived text, version
precondition), resource links (http(s)-only validation, reorder permutation),
status-update history and health chip, edit/delete rules, discussion reuse of
the EAB-85 comment table with @mentions feeding EAB-86 notifications, the
project-private 404/403 matrix and the webhook outbox mapping.
"""

from __future__ import annotations

import asyncio

from sqlalchemy import select

from app.events import ActivityEvent
from app.models import (
    ActivityEvent as ActivityEventRow,
)
from app.models import (
    Comment,
    CommentMention,
    Notification,
    ProjectStatusUpdate,
    WebhookDelivery,
    WebhookSubscription,
)
from app.services.webhooks import enqueue_activity_deliveries
from tests.api_helpers import (
    add_project_member,
    add_workspace_member,
    create_seeded_project,
    create_user,
    create_workspace,
    error_identity,
)

BRIEF = {
    "root": {
        "type": "root",
        "children": [
            {
                "type": "paragraph",
                "children": [{"type": "text", "text": "Ship the overview"}],
            }
        ],
    }
}


def _doc(text: str) -> dict:
    return {
        "root": {
            "type": "root",
            "children": [{"type": "paragraph", "children": [{"type": "text", "text": text}]}],
        }
    }


async def _env(db_session):
    owner = await create_user(db_session, "owner-overview")
    member = await create_user(db_session, "member-overview")
    other = await create_user(db_session, "other-overview")
    viewer = await create_user(db_session, "viewer-overview")
    admin = await create_user(db_session, "admin-overview")
    outsider = await create_user(db_session, "outsider-overview")
    workspace = await create_workspace(db_session, name="Overview")
    for user, role in (
        (owner, "owner"),
        (member, "member"),
        (other, "member"),
        (viewer, "viewer"),
        (admin, "admin"),
    ):
        await add_workspace_member(db_session, workspace, user, role)
    project, board, todo, doing, done = await create_seeded_project(
        db_session, workspace, name="Overview Project", key_prefix="OVW"
    )
    for user, role in (
        (owner, "owner"),
        (member, "member"),
        (other, "member"),
        (viewer, "viewer"),
        (admin, "admin"),
    ):
        await add_project_member(db_session, project, user, role)
    return {
        "owner": owner,
        "member": member,
        "other": other,
        "viewer": viewer,
        "admin": admin,
        "outsider": outsider,
        "workspace": workspace,
        "project": project,
    }


async def test_overview_defaults_brief_round_trip_and_clearing(authed_client, db_session) -> None:
    env = await _env(db_session)
    base = f"/api/v1/projects/{env['project'].id}/overview"
    async with authed_client(env["viewer"]) as viewer:
        response = await viewer.get(base)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body == {
            "project_id": env["project"].id,
            "brief_json": None,
            "brief_text": "",
            "key_facts": [],
            "resources": [],
            "health": None,
            "latest_status_update": None,
            "version": 1,
            "updated_by": None,
            "updated_at": None,
        }
    async with authed_client(env["member"]) as member:
        patched = await member.patch(
            base,
            json={
                "brief_json": BRIEF,
                "key_facts": [{"label": "Owner", "value": "Ada"}],
                "version": 1,
            },
        )
        assert patched.status_code == 200, patched.text
        body = patched.json()
        assert body["brief_json"] == BRIEF
        # Text is always derived server-side from the editor document.
        assert body["brief_text"] == "Ship the overview"
        assert body["key_facts"] == [{"label": "Owner", "value": "Ada"}]
        assert body["version"] == 2
        assert body["updated_by"]["id"] == env["member"].id
        assert body["updated_at"] is not None
        cleared = await member.patch(base, json={"brief_json": None, "key_facts": [], "version": 2})
        assert cleared.status_code == 200, cleared.text
        assert cleared.json()["brief_json"] is None
        assert cleared.json()["brief_text"] == ""
        assert cleared.json()["key_facts"] == []
        assert cleared.json()["version"] == 3
        # Malformed editor documents are a field 422, never a 500.
        bad = await member.patch(base, json={"brief_json": {"not": "lexical"}, "version": 3})
        assert bad.status_code == 422, bad.text
        assert bad.json()["code"] == "invalid_editor_json"
        assert bad.json()["errors"][0]["field"] == "brief_json"
        # Too-long key facts are rejected by the schema.
        long_fact = await member.patch(
            base,
            json={"key_facts": [{"label": "x" * 101, "value": "y"}], "version": 3},
        )
        assert long_fact.status_code == 422, long_fact.text
        # The list itself is bounded (matching the MCP declaration).
        too_many = await member.patch(
            base,
            json={
                "key_facts": [{"label": str(i), "value": "v"} for i in range(51)],
                "version": 3,
            },
        )
        assert too_many.status_code == 422, too_many.text
        # Omitting version is a schema error, never last-write-wins.
        no_version = await member.patch(base, json={"brief_json": BRIEF})
        assert no_version.status_code == 422, no_version.text
        assert no_version.json()["errors"][0]["field"] == "version"


async def test_overview_version_precondition(authed_client, db_session) -> None:
    env = await _env(db_session)
    base = f"/api/v1/projects/{env['project'].id}/overview"
    async with authed_client(env["member"]) as member:
        first = await member.patch(base, json={"brief_json": BRIEF, "version": 1})
        assert first.status_code == 200, first.text
        stale = await member.patch(base, json={"brief_json": BRIEF, "version": 1})
        assert stale.status_code == 409, stale.text
        assert stale.json()["code"] == "version_conflict"
        fresh = await member.patch(
            base, json={"brief_json": _doc("Second"), "version": first.json()["version"]}
        )
        assert fresh.status_code == 200, fresh.text
        assert fresh.json()["brief_text"] == "Second"


async def test_resource_links_validation_order_and_permissions(authed_client, db_session) -> None:
    env = await _env(db_session)
    base = f"/api/v1/projects/{env['project'].id}/overview/resources"
    async with authed_client(env["member"]) as member:
        for bad in (
            "javascript:alert(1)",
            "data:text/html,<script>alert(1)</script>",
            "ftp://example.com/file",
            "/relative/path",
            "https://user:secret@example.com/",
            "https://exa mple.com/",
        ):
            response = await member.post(base, json={"label": "Bad", "url": bad})
            assert response.status_code == 422, (bad, response.text)
            assert response.json()["code"] == "invalid_resource_url"
        # An empty URL is rejected by the schema before the URL validator.
        empty = await member.post(base, json={"label": "Bad", "url": ""})
        assert empty.status_code == 422, empty.text
        first = await member.post(base, json={"label": "Docs", "url": "https://example.com/docs"})
        assert first.status_code == 201, first.text
        second = await member.post(base, json={"label": "Repo", "url": "http://example.org/repo"})
        third = await member.post(base, json={"label": "Chat", "url": "https://chat.example.com"})
        ids = [first.json()["id"], second.json()["id"], third.json()["id"]]
        assert first.json()["created_by"]["id"] == env["member"].id
        # Overview read carries the ordered resources.
        overview = await member.get(f"/api/v1/projects/{env['project'].id}/overview")
        assert [row["id"] for row in overview.json()["resources"]] == ids
        reordered = await member.put(
            f"{base}/order", json={"resource_ids": [ids[2], ids[0], ids[1]]}
        )
        assert reordered.status_code == 200, reordered.text
        assert [row["id"] for row in reordered.json()["items"]] == [ids[2], ids[0], ids[1]]
        overview = await member.get(f"/api/v1/projects/{env['project'].id}/overview")
        assert [row["id"] for row in overview.json()["resources"]] == [ids[2], ids[0], ids[1]]
        for bad_order in ([ids[0]], [ids[0], ids[0], ids[1]], [*ids, 999999], []):
            response = await member.put(f"{base}/order", json={"resource_ids": bad_order})
            assert response.status_code == 422, (bad_order, response.text)
            assert response.json()["code"] == "invalid_resource_order"
        patched = await member.patch(
            f"{base}/{ids[0]}", json={"label": "Handbook", "url": "https://example.com/handbook"}
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["label"] == "Handbook"
        assert patched.json()["url"] == "https://example.com/handbook"
        deleted = await member.delete(f"{base}/{ids[1]}")
        assert deleted.status_code == 204, deleted.text
        assert (await member.delete(f"{base}/{ids[1]}")).status_code == 404
    async with authed_client(env["viewer"]) as viewer:
        denied = await viewer.post(base, json={"label": "x", "url": "https://example.com"})
        assert denied.status_code == 403, denied.text
        readable = await viewer.get(f"/api/v1/projects/{env['project'].id}/overview")
        assert readable.status_code == 200
    async with authed_client(env["outsider"]) as outsider:
        hidden = await outsider.get(f"/api/v1/projects/{env['project'].id}/overview")
        assert hidden.status_code == 404, hidden.text
        hidden = await outsider.post(base, json={"label": "x", "url": "https://example.com"})
        assert hidden.status_code == 404, hidden.text


async def test_status_updates_history_health_and_edit_rules(authed_client, db_session) -> None:
    env = await _env(db_session)
    project = env["project"]
    base = f"/api/v1/projects/{project.id}/status-updates"
    async with authed_client(env["member"]) as member:
        created = await member.post(
            base, json={"state": "at_risk", "title": "Dependency slip", "body_json": _doc("Risk")}
        )
        assert created.status_code == 201, created.text
        update = created.json()
        assert update["author"]["id"] == env["member"].id
        assert update["body_text"] == "Risk"
        assert update["version"] == 1
        assert update["comment_count"] == 0
        assert update["edited_at"] is None
        overview = await member.get(f"/api/v1/projects/{project.id}/overview")
        assert overview.json()["health"] == "at_risk"
        assert overview.json()["latest_status_update"]["id"] == update["id"]
        second = await member.post(base, json={"state": "on_track", "title": "Back on track"})
        assert second.status_code == 201, second.text
        # The latest update (highest id) drives the chip, not the first.
        overview = await member.get(f"/api/v1/projects/{project.id}/overview")
        assert overview.json()["health"] == "on_track"
        assert overview.json()["latest_status_update"]["id"] == second.json()["id"]
        history = await member.get(base)
        assert [row["id"] for row in history.json()["items"]] == [
            second.json()["id"],
            update["id"],
        ]
        paged = await member.get(base, params={"limit": 1, "offset": 1})
        assert [row["id"] for row in paged.json()["items"]] == [update["id"]]
        edited = await member.patch(
            f"{base}/{update['id']}",
            json={"state": "off_track", "title": "Now off track", "version": 1},
        )
        assert edited.status_code == 200, edited.text
        assert edited.json()["state"] == "off_track"
        assert edited.json()["version"] == 2
        assert edited.json()["edited_at"] is not None
        stale = await member.patch(f"{base}/{update['id']}", json={"title": "Stale", "version": 1})
        assert stale.status_code == 409, stale.text
        assert stale.json()["code"] == "version_conflict"
        # Bad state values never reach the database.
        bad_state = await member.post(base, json={"state": "blocked", "title": "x"})
        assert bad_state.status_code == 422, bad_state.text
    async with authed_client(env["other"]) as other:
        denied = await other.patch(f"{base}/{update['id']}", json={"title": "Hijack", "version": 1})
        assert denied.status_code == 403, denied.text
        assert (await other.delete(f"{base}/{update['id']}")).status_code == 403
    async with authed_client(env["admin"]) as admin:
        # Workspace/project admins may moderate any status update.
        moderated = await admin.patch(
            f"{base}/{update['id']}", json={"title": "Admin edit", "version": 2}
        )
        assert moderated.status_code == 200, moderated.text
        assert moderated.json()["title"] == "Admin edit"
    async with authed_client(env["viewer"]) as viewer:
        assert (await viewer.get(base)).status_code == 200
        denied = await viewer.post(base, json={"state": "on_track", "title": "x"})
        assert denied.status_code == 403, denied.text
    async with authed_client(env["outsider"]) as outsider:
        assert (await outsider.get(base)).status_code == 404
        assert (await outsider.get(f"{base}/{update['id']}")).status_code == 404
    async with authed_client(env["member"]) as member:
        deleted = await member.delete(f"{base}/{second.json()['id']}")
        assert deleted.status_code == 204, deleted.text
        assert (await member.get(f"{base}/{second.json()['id']}")).status_code == 404
        # Deleting the latest update falls the chip back to the next one.
        overview = await member.get(f"/api/v1/projects/{project.id}/overview")
        assert overview.json()["health"] == "off_track"


async def test_status_update_discussion_mentions_and_notifications(
    authed_client, db_session
) -> None:
    env = await _env(db_session)
    project = env["project"]
    async with authed_client(env["owner"]) as owner:
        update = await owner.post(
            f"/api/v1/projects/{project.id}/status-updates",
            json={"state": "on_track", "title": "Weekly", "body_json": _doc("All good")},
        )
        assert update.status_code == 201, update.text
    update_id = update.json()["id"]
    comments = f"/api/v1/projects/{project.id}/status-updates/{update_id}/comments"
    async with authed_client(env["member"]) as member:
        posted = await member.post(
            comments,
            json={"body_json": _doc("Thanks @viewer-overview, please review.")},
        )
        assert posted.status_code == 201, posted.text
        comment = posted.json()
        assert comment["task_id"] is None
        assert comment["status_update_id"] == update_id
        assert comment["author"]["id"] == env["member"].id
        # Mentions resolve against users who can already see the project.
        mention = await db_session.scalar(
            select(CommentMention).where(
                CommentMention.comment_id == comment["id"],
                CommentMention.user_id == env["viewer"].id,
            )
        )
        assert mention is not None
        notified = await db_session.scalar(
            select(Notification).where(
                Notification.user_id == env["viewer"].id,
                Notification.type == "mention",
            )
        )
        assert notified is not None
        assert notified.project_id == project.id
        assert notified.task_id is None
        assert notified.url_path == f"/projects/{project.id}?view=overview"
        # The update author hears about the comment too (not a mention).
        author_notice = await db_session.scalar(
            select(Notification).where(
                Notification.user_id == env["owner"].id,
                Notification.type == "comment",
            )
        )
        assert author_notice is not None
        verbs = set(
            (
                await db_session.scalars(
                    select(ActivityEventRow.verb).where(
                        ActivityEventRow.project_id == project.id,
                        ActivityEventRow.verb.like("comment.%"),
                    )
                )
            ).all()
        )
        assert {"comment.added", "comment.mentioned"} <= verbs
        edited = await member.patch(
            f"{comments}/{comment['id']}", json={"body_json": _doc("Edited")}
        )
        assert edited.status_code == 200, edited.text
        assert edited.json()["body_text"] == "Edited"
    async with authed_client(env["other"]) as other:
        # Only the author may edit or delete a discussion comment.
        assert (
            await other.patch(f"{comments}/{comment['id']}", json={"body_json": _doc("No")})
        ).status_code == 403
        assert (await other.delete(f"{comments}/{comment['id']}")).status_code == 403
    async with authed_client(env["viewer"]) as viewer:
        listed = await viewer.get(comments)
        assert listed.status_code == 200, listed.text
        assert [row["id"] for row in listed.json()["items"]] == [comment["id"]]
        denied = await viewer.post(comments, json={"body_json": _doc("Read only")})
        assert denied.status_code == 403, denied.text
    async with authed_client(env["outsider"]) as outsider:
        assert (await outsider.get(comments)).status_code == 404
        assert (await outsider.post(comments, json={"body_json": _doc("Nope")})).status_code == 404
    async with authed_client(env["member"]) as member:
        deleted = await member.delete(f"{comments}/{comment['id']}")
        assert deleted.status_code == 204, deleted.text
        assert (await member.get(comments)).json()["items"] == []


async def test_status_update_feeds_the_webhook_outbox(authed_client, db_session) -> None:
    env = await _env(db_session)
    project = env["project"]
    subscription = WebhookSubscription(
        project_id=project.id,
        url="https://example.com/hook",
        secret_ciphertext="not-decrypted-by-enqueue",
        event_types=["project.status_updated"],
        is_active=True,
        created_by_id=env["owner"].id,
    )
    db_session.add(subscription)
    await db_session.commit()
    async with authed_client(env["member"]) as member:
        created = await member.post(
            f"/api/v1/projects/{project.id}/status-updates",
            json={"state": "on_hold", "title": "Waiting on legal"},
        )
        assert created.status_code == 201, created.text
        edited = await member.patch(
            f"/api/v1/projects/{project.id}/status-updates/{created.json()['id']}",
            json={"state": "at_risk", "version": 1},
        )
        assert edited.status_code == 200, edited.text
    rows = list(
        (
            await db_session.scalars(
                select(ActivityEventRow)
                .where(
                    ActivityEventRow.project_id == project.id,
                    ActivityEventRow.verb.like("project.status_update_%"),
                )
                .order_by(ActivityEventRow.id)
            )
        ).all()
    )
    assert [row.verb for row in rows] == [
        "project.status_update_created",
        "project.status_update_edited",
    ]
    inserted = 0
    for row in rows:
        inserted += await enqueue_activity_deliveries(
            db_session,
            ActivityEvent(
                activity_id=row.id,
                verb=row.verb,
                workspace_id=row.workspace_id,
                project_id=row.project_id,
                task_id=row.task_id,
                changes=row.changes,
            ),
        )
    assert inserted == 2
    deliveries = list((await db_session.scalars(select(WebhookDelivery))).all())
    assert {delivery.event_type for delivery in deliveries} == {"project.status_updated"}
    assert all(delivery.subscription_id == subscription.id for delivery in deliveries)
    assert all(delivery.payload["event"] == "project.status_updated" for delivery in deliveries)


async def test_overview_writes_record_activity_without_content(authed_client, db_session) -> None:
    env = await _env(db_session)
    project = env["project"]
    base = f"/api/v1/projects/{project.id}/overview"
    async with authed_client(env["member"]) as member:
        assert (
            await member.patch(base, json={"brief_json": BRIEF, "version": 1})
        ).status_code == 200
        first = (
            await member.post(
                base + "/resources", json={"label": "Docs", "url": "https://example.com"}
            )
        ).json()
        second = (
            await member.post(
                base + "/resources", json={"label": "Repo", "url": "https://example.org"}
            )
        ).json()
        reordered = await member.put(
            base + "/resources/order", json={"resource_ids": [second["id"], first["id"]]}
        )
        assert reordered.status_code == 200, reordered.text
        assert (await member.delete(base + f"/resources/{first['id']}")).status_code == 204
    rows = list(
        (
            await db_session.scalars(
                select(ActivityEventRow)
                .where(ActivityEventRow.project_id == project.id)
                .order_by(ActivityEventRow.id)
            )
        ).all()
    )
    assert [row.verb for row in rows] == [
        "project.overview_updated",
        "project.resource_added",
        "project.resource_added",
        "project.resources_reordered",
        "project.resource_removed",
    ]
    # Editor content never enters the activity changes payload.
    assert rows[0].changes == {"brief": True}
    for row in rows:
        assert "Ship the overview" not in str(row.changes)


async def test_status_update_delete_cascades_discussion(authed_client, db_session) -> None:
    env = await _env(db_session)
    project = env["project"]
    async with authed_client(env["member"]) as member:
        update = await member.post(
            f"/api/v1/projects/{project.id}/status-updates",
            json={"state": "complete", "title": "Shipped"},
        )
        update_id = update.json()["id"]
        comment = await member.post(
            f"/api/v1/projects/{project.id}/status-updates/{update_id}/comments",
            json={"body_json": _doc("Nice")},
        )
        assert comment.status_code == 201, comment.text
        comment_id = comment.json()["id"]
        assert (
            await member.delete(f"/api/v1/projects/{project.id}/status-updates/{update_id}")
        ).status_code == 204
    assert await db_session.get(ProjectStatusUpdate, update_id) is None
    assert await db_session.get(Comment, comment_id) is None


async def test_overview_first_write_race_serialises(authed_client, db_session) -> None:
    env = await _env(db_session)
    base = f"/api/v1/projects/{env['project'].id}/overview"
    async with authed_client(env["member"]) as client:
        first, second = await asyncio.gather(
            client.patch(base, json={"brief_json": BRIEF, "version": 1}),
            client.patch(base, json={"brief_json": _doc("Second"), "version": 1}),
        )
        # One request creates the row and wins; the other blocks on the row
        # lock, then sees version 2 and is a clean 409 (never a PK 500).
        assert sorted([first.status_code, second.status_code]) == [200, 409], (
            first.text,
            second.text,
        )
        stored = await client.get(base)
        assert stored.json()["version"] == 2


async def test_status_update_concurrent_edits_conflict(authed_client, db_session) -> None:
    env = await _env(db_session)
    base = f"/api/v1/projects/{env['project'].id}/status-updates"
    async with authed_client(env["member"]) as client:
        created = await client.post(base, json={"state": "on_track", "title": "Race"})
        update_id = created.json()["id"]
        first, second = await asyncio.gather(
            client.patch(f"{base}/{update_id}", json={"title": "A", "version": 1}),
            client.patch(f"{base}/{update_id}", json={"title": "B", "version": 1}),
        )
        assert sorted([first.status_code, second.status_code]) == [200, 409], (
            first.text,
            second.text,
        )
        final = await client.get(f"{base}/{update_id}")
        assert final.json()["version"] == 2


async def test_task_comment_routes_hide_status_update_comments(authed_client, db_session) -> None:
    env = await _env(db_session)
    project = env["project"]
    async with authed_client(env["member"]) as member:
        update = await member.post(
            f"/api/v1/projects/{project.id}/status-updates",
            json={"state": "on_track", "title": "Weekly"},
        )
        comment = await member.post(
            f"/api/v1/projects/{project.id}/status-updates/{update.json()['id']}/comments",
            json={"body_json": _doc("hello")},
        )
        comment_id = comment.json()["id"]
        for response in (
            await member.patch(f"/api/v1/comments/{comment_id}", json={"body_json": _doc("x")}),
            await member.delete(f"/api/v1/comments/{comment_id}"),
            await member.post(f"/api/v1/comments/{comment_id}/reactions", json={"emoji": "👍"}),
            await member.post(f"/api/v1/comments/{comment_id}/resolve"),
        ):
            assert response.status_code == 404, response.text
            assert response.json()["code"] == "not_found"
    async with authed_client(env["outsider"]) as outsider:
        # Uniform 404 either way: a status-update comment id is not an
        # existence oracle across projects (it used to be a 500).
        hidden = await outsider.patch(
            f"/api/v1/comments/{comment_id}", json={"body_json": _doc("x")}
        )
        missing = await outsider.patch("/api/v1/comments/999999", json={"body_json": _doc("x")})
        assert hidden.status_code == missing.status_code == 404
        assert error_identity(hidden.json()) == error_identity(missing.json())


async def test_edit_added_mention_notifies_like_a_new_comment(authed_client, db_session) -> None:
    env = await _env(db_session)
    project = env["project"]
    async with authed_client(env["owner"]) as owner:
        update = await owner.post(
            f"/api/v1/projects/{project.id}/status-updates",
            json={"state": "on_track", "title": "Weekly"},
        )
    update_id = update.json()["id"]
    comments = f"/api/v1/projects/{project.id}/status-updates/{update_id}/comments"
    async with authed_client(env["member"]) as member:
        comment = await member.post(comments, json={"body_json": _doc("no mention yet")})
        comment_id = comment.json()["id"]
    assert (
        await db_session.scalar(
            select(CommentMention).where(
                CommentMention.comment_id == comment_id,
                CommentMention.user_id == env["viewer"].id,
            )
        )
        is None
    )
    async with authed_client(env["member"]) as member:
        edited = await member.patch(
            f"{comments}/{comment_id}",
            json={"body_json": _doc("now @viewer-overview see this")},
        )
        assert edited.status_code == 200, edited.text
    mention = await db_session.scalar(
        select(CommentMention).where(
            CommentMention.comment_id == comment_id,
            CommentMention.user_id == env["viewer"].id,
        )
    )
    assert mention is not None
    notice = await db_session.scalar(
        select(Notification).where(
            Notification.user_id == env["viewer"].id,
            Notification.type == "mention",
        )
    )
    assert notice is not None
    activity = await db_session.scalar(
        select(ActivityEventRow).where(
            ActivityEventRow.verb == "comment.mentioned",
            ActivityEventRow.project_id == project.id,
        )
    )
    assert activity is not None
    assert activity.changes is not None
    assert activity.changes["mentioned_user_ids"] == [env["viewer"].id]


async def test_deleting_status_comment_soft_deletes_replies(authed_client, db_session) -> None:
    env = await _env(db_session)
    project = env["project"]
    async with authed_client(env["member"]) as member:
        update = await member.post(
            f"/api/v1/projects/{project.id}/status-updates",
            json={"state": "on_track", "title": "Weekly"},
        )
        comments = f"/api/v1/projects/{project.id}/status-updates/{update.json()['id']}/comments"
        parent = await member.post(comments, json={"body_json": _doc("parent")})
        parent_id = parent.json()["id"]
        reply = await member.post(
            comments, json={"body_json": _doc("reply"), "parent_comment_id": parent_id}
        )
        assert reply.status_code == 201, reply.text
        reply_id = reply.json()["id"]
        assert (await member.delete(f"{comments}/{parent_id}")).status_code == 204
        listed = await member.get(comments)
        assert listed.json()["items"] == []
    stored_reply = await db_session.get(Comment, reply_id)
    assert stored_reply is not None and stored_reply.deleted_at is not None


async def test_resource_url_rejects_invalid_ports_and_control_characters(
    authed_client, db_session
) -> None:
    env = await _env(db_session)
    base = f"/api/v1/projects/{env['project'].id}/overview/resources"
    async with authed_client(env["member"]) as member:
        for bad in (
            "https://example.com:bad",
            "https://example.com:99999",
            "https://example.com/\x7f",
            "https://example.com/a\u0085b",
        ):
            response = await member.post(base, json={"label": "Bad", "url": bad})
            assert response.status_code == 422, (repr(bad), response.text)
            assert response.json()["code"] == "invalid_resource_url"
        # Valid ports stay accepted.
        good = await member.post(base, json={"label": "Port", "url": "https://example.com:8443/x"})
        assert good.status_code == 201, good.text


async def test_project_notifications_appear_in_the_inbox(authed_client, db_session) -> None:
    env = await _env(db_session)
    project = env["project"]
    async with authed_client(env["member"]) as member:
        update = await member.post(
            f"/api/v1/projects/{project.id}/status-updates",
            json={"state": "at_risk", "title": "Dependency slip"},
        )
        assert update.status_code == 201, update.text
    async with authed_client(env["owner"]) as owner:
        inbox = await owner.get("/api/v1/inbox")
        assert inbox.status_code == 200, inbox.text
        project_entries = [entry for entry in inbox.json()["items"] if entry["task_id"] is None]
        assert len(project_entries) == 1
        entry = project_entries[0]
        assert entry["status_update_id"] == update.json()["id"]
        assert entry["project_id"] == project.id
        assert entry["task_key"] is None and entry["task_title"] is None
        assert entry["notification_title"]
        assert entry["url_path"] == f"/projects/{project.id}?view=overview"
        # The nav badge counts it and marking read clears it.
        unread = await owner.get("/api/v1/inbox/unread-count")
        assert unread.json()["unread"] == 1
        # Mark-all-read honours the project filter for project-scoped rows:
        # they have no Task, so a Task.project_id filter used to skip them.
        marked = await owner.post("/api/v1/inbox/read-all", params={"project_id": project.id})
        assert marked.json()["marked"] == 1
        assert (await owner.get("/api/v1/inbox/unread-count")).json()["unread"] == 0
        # Turning in-app notifications off empties the inbox (derived view).
        preferences = await owner.get("/api/v1/notification-preferences")
        version = preferences.json()["version"]
        off = await owner.put(
            "/api/v1/notification-preferences",
            json={"expected_version": version, "in_app_enabled": False},
        )
        assert off.status_code == 200, off.text
        assert (await owner.get("/api/v1/inbox")).json()["items"] == []
        back_on = await owner.put(
            "/api/v1/notification-preferences",
            json={"expected_version": off.json()["version"], "in_app_enabled": True},
        )
        assert back_on.status_code == 200, back_on.text
        assert (await owner.get("/api/v1/inbox")).json()["items"]
        # A project mute hides the entry from the list and the badge.
        mute = await owner.post("/api/v1/notification-mutes", json={"project_id": project.id})
        assert mute.status_code == 201, mute.text
        muted = await owner.get("/api/v1/inbox")
        assert all(row["id"] != entry["id"] for row in muted.json()["items"])
        assert (await owner.get("/api/v1/inbox/unread-count")).json()["unread"] == 0
    async with authed_client(env["outsider"]) as outsider:
        # Project-private: an invisible project's notifications never leak.
        assert (await outsider.get("/api/v1/inbox")).json()["items"] == []
