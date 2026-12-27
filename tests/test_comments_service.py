"""Shared comment/@mention service: visibility policy, diffing and activity shape.

The parser itself is covered DB-free in ``test_mentions``; these tests pin the
shared service rules both task comments and status-update discussion call.
"""

from __future__ import annotations

from sqlalchemy import select

from app.models import Comment, CommentMention
from app.services.comments import (
    mention_usernames,
    mentionable_users,
    record_mention_activity,
    sync_mentions,
)
from tests.api_helpers import (
    add_project_member,
    add_workspace_member,
    create_seeded_project,
    create_task,
    create_user,
    create_workspace,
)


async def _env(db_session):
    actor = await create_user(db_session, "mention-actor")
    member = await create_user(db_session, "mention-member")
    workspace_admin = await create_user(db_session, "mention-ws-admin")
    instance_admin = await create_user(db_session, "mention-instance-admin", is_instance_admin=True)
    disabled_member = await create_user(db_session, "mention-disabled")
    outsider = await create_user(db_session, "mention-outsider")
    workspace = await create_workspace(db_session, name="Mention Service")
    await add_workspace_member(db_session, workspace, actor, "owner")
    await add_workspace_member(db_session, workspace, member, "member")
    await add_workspace_member(db_session, workspace, workspace_admin, "admin")
    await add_workspace_member(db_session, workspace, disabled_member, "member")
    project, _board, todo, _doing, _done = await create_seeded_project(
        db_session, workspace, name="Mention Service Project", key_prefix="MNT"
    )
    for user, role in (
        (actor, "owner"),
        (member, "member"),
        (disabled_member, "member"),
    ):
        await add_project_member(db_session, project, user, role)
    task = await create_task(db_session, project, todo, actor, title="Mention target")
    return {
        "actor": actor,
        "member": member,
        "workspace_admin": workspace_admin,
        "instance_admin": instance_admin,
        "disabled_member": disabled_member,
        "outsider": outsider,
        "workspace": workspace,
        "project": project,
        "task": task,
        "todo": todo,
    }


async def test_mentionable_users_follows_visibility_and_excludes_actor(db_session) -> None:
    env = await _env(db_session)
    disabled = env["disabled_member"]
    disabled.is_disabled = True
    await db_session.commit()
    usernames = mention_usernames(
        " ".join(
            f"@{user.username}"
            for user in (
                env["actor"],
                env["member"],
                disabled,
                env["workspace_admin"],
                env["instance_admin"],
                env["outsider"],
            )
        )
    )
    users = await mentionable_users(db_session, env["project"], usernames, env["actor"].id)
    assert {user.id for user in users} == {
        env["member"].id,
        env["workspace_admin"].id,
        env["instance_admin"].id,
    }
    assert await mentionable_users(db_session, env["project"], set(), env["actor"].id) == []


async def test_sync_mentions_replaces_rows_and_returns_only_new_users(db_session) -> None:
    env = await _env(db_session)
    member = env["member"]
    workspace_admin = env["workspace_admin"]
    comment = Comment(
        task_id=env["task"].id,
        author_id=env["actor"].id,
        body_json=None,
        body_text="",
    )
    db_session.add(comment)
    await db_session.commit()

    first = await sync_mentions(
        db_session,
        comment,
        env["project"],
        env["actor"],
        f"Hello @{member.username} and @{env['outsider'].username}",
    )
    assert {user.id for user in first} == {member.id}
    await db_session.commit()
    rows = (
        await db_session.scalars(
            select(CommentMention).where(CommentMention.comment_id == comment.id)
        )
    ).all()
    assert {row.user_id for row in rows} == {member.id}

    again = await sync_mentions(
        db_session,
        comment,
        env["project"],
        env["actor"],
        f"Still @{member.username}",
    )
    assert again == []

    replaced = await sync_mentions(
        db_session,
        comment,
        env["project"],
        env["actor"],
        f"Now @{workspace_admin.username}",
    )
    assert {user.id for user in replaced} == {workspace_admin.id}
    await db_session.commit()
    rows = (
        await db_session.scalars(
            select(CommentMention).where(CommentMention.comment_id == comment.id)
        )
    ).all()
    assert {row.user_id for row in rows} == {workspace_admin.id}


async def test_record_mention_activity_shape_for_task_and_status_update(db_session) -> None:
    env = await _env(db_session)
    member = env["member"]
    comment = Comment(
        task_id=env["task"].id,
        author_id=env["actor"].id,
        body_json=None,
        body_text="hello",
    )
    db_session.add(comment)
    await db_session.commit()

    assert (
        await record_mention_activity(
            db_session,
            workspace_id=env["workspace"].id,
            project_id=env["project"].id,
            task_id=env["task"].id,
            status_update_id=None,
            comment_id=comment.id,
            actor_id=env["actor"].id,
            users=[],
        )
        is None
    )

    task_row = await record_mention_activity(
        db_session,
        workspace_id=env["workspace"].id,
        project_id=env["project"].id,
        task_id=env["task"].id,
        status_update_id=None,
        comment_id=comment.id,
        actor_id=env["actor"].id,
        users=[member],
    )
    assert task_row is not None
    assert task_row.verb == "comment.mentioned"
    assert task_row.task_id == env["task"].id
    assert task_row.changes == {
        "comment_id": comment.id,
        "mentioned_user_ids": [member.id],
    }

    status_row = await record_mention_activity(
        db_session,
        workspace_id=env["workspace"].id,
        project_id=env["project"].id,
        task_id=None,
        status_update_id=4242,
        comment_id=comment.id,
        actor_id=env["actor"].id,
        users=[member],
    )
    assert status_row is not None
    assert status_row.task_id is None
    assert status_row.changes == {
        "comment_id": comment.id,
        "status_update_id": 4242,
        "mentioned_user_ids": [member.id],
    }
