"""Shared comment and @mention helpers.

Task comments (app.api.comments) and project status-update discussion
(app.services.overview) share one mention policy: parse plain-text @tokens,
resolve them only against enabled users who can already see the project
(project members, workspace admins, instance admins; never the actor), diff
the comment_mention rows and record the ``comment.mentioned`` activity row
when new mentions appear. Visibility, diffing and activity shape live here so
both surfaces cannot drift. Reaction summaries and the single-comment read
used by the task-comment routes live here too, so the API layer stays thin.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.activity import record_activity
from app.models import ActivityEvent as ActivityEventRow
from app.models import (
    Comment,
    CommentMention,
    CommentReaction,
    Project,
    ProjectMember,
    User,
    WorkspaceMember,
)
from app.schemas.comments import CommentReactionRead, CommentRead, comment_read
from app.services.users import users_by_id

# @username tokens (username charset is conservative: letters, digits, _ . -).
_MENTION_RE = re.compile(r"(?<![A-Za-z0-9_.-])@([A-Za-z0-9][A-Za-z0-9_.-]{0,149})")

#: Trailing characters a sentence may glue onto a mention ("@alice." / "@bob!").
_MENTION_TRAILING = "._-"


def mention_usernames(text: str) -> set[str]:
    """Usernames referenced by @tokens, lowercased with trailing punctuation stripped.

    Mentions are plain text, so a sentence-ending period or hyphen is not part
    of the name. Matching against users is case-insensitive; usernames outside
    the supported charset (letters, digits, `_`, `.`, `-`) cannot be
    mentioned by token.
    """
    names: set[str] = set()
    for match in _MENTION_RE.finditer(text or ""):
        name = match.group(1).rstrip(_MENTION_TRAILING)
        if name:
            names.add(name.lower())
    return names


async def mentionable_users(
    db: AsyncSession, project: Project, usernames: set[str], actor_id: int
) -> list[User]:
    """Users named in the text who can already see the project (never the actor)."""
    if not usernames:
        return []
    candidates = (
        await db.scalars(
            select(User).where(
                func.lower(User.username).in_(usernames),
                User.is_disabled.is_(False),
                User.id != actor_id,
            )
        )
    ).all()
    if not candidates:
        return []
    project_member_ids = set(
        (
            await db.scalars(
                select(ProjectMember.user_id).where(ProjectMember.project_id == project.id)
            )
        ).all()
    )
    workspace_admin_ids = set(
        (
            await db.scalars(
                select(WorkspaceMember.user_id).where(
                    WorkspaceMember.workspace_id == project.workspace_id,
                    WorkspaceMember.role.in_(("owner", "admin")),
                )
            )
        ).all()
    )
    return [
        user
        for user in candidates
        if user.id in project_member_ids or user.id in workspace_admin_ids or user.is_instance_admin
    ]


async def sync_mentions(
    db: AsyncSession, comment: Comment, project: Project, actor: User, text: str
) -> list[User]:
    """Replace a comment's resolved mentions; returns the newly added users."""
    existing_ids = set(
        (
            await db.scalars(
                select(CommentMention.user_id).where(CommentMention.comment_id == comment.id)
            )
        ).all()
    )
    await db.execute(delete(CommentMention).where(CommentMention.comment_id == comment.id))
    users = await mentionable_users(db, project, mention_usernames(text), actor.id)
    for user in users:
        db.add(CommentMention(comment_id=comment.id, user_id=user.id))
    return [user for user in users if user.id not in existing_ids]


async def record_mention_activity(
    db: AsyncSession,
    *,
    workspace_id: int,
    project_id: int,
    task_id: int | None,
    status_update_id: int | None,
    comment_id: int,
    actor_id: int,
    users: Sequence[User],
) -> ActivityEventRow | None:
    """One `comment.mentioned` event for the newly mentioned users, if any.

    The inbox correlates on this verb plus `mentioned_user_ids`, so a mention
    added later never resurfaces the comment's older activity retroactively.
    Task comments omit `status_update_id`; status-update comments include it
    so their inbox entries link to the discussion they belong to.
    """
    if not users:
        return None
    changes: dict[str, object] = {"comment_id": comment_id}
    if status_update_id is not None:
        changes["status_update_id"] = status_update_id
    changes["mentioned_user_ids"] = [user.id for user in users]
    return await record_activity(
        db,
        workspace_id=workspace_id,
        project_id=project_id,
        task_id=task_id,
        actor_id=actor_id,
        verb="comment.mentioned",
        changes=changes,
    )


async def reaction_summaries(
    db: AsyncSession, comment_ids: Iterable[int], me_id: int
) -> dict[int, list[CommentReactionRead]]:
    """Aggregate reactions per comment and emoji, first-reacted order."""
    ids = list(comment_ids)
    grouped: dict[int, list[CommentReactionRead]] = {comment_id: [] for comment_id in ids}
    if not ids:
        return grouped
    rows = (
        await db.scalars(
            select(CommentReaction)
            .where(CommentReaction.comment_id.in_(ids))
            .order_by(CommentReaction.created_at, CommentReaction.id)
        )
    ).all()
    for row in rows:
        summaries = grouped.setdefault(row.comment_id, [])
        existing = next((item for item in summaries if item.emoji == row.emoji), None)
        if existing is None:
            summaries.append(
                CommentReactionRead(emoji=row.emoji, count=1, reacted_by_me=row.user_id == me_id)
            )
        else:
            existing.count += 1
            existing.reacted_by_me = existing.reacted_by_me or row.user_id == me_id
    return grouped


async def one_comment_read(
    db: AsyncSession, comment: Comment, author: User, me_id: int
) -> CommentRead:
    """Single-comment read including resolver and reaction summaries."""
    reactions = await reaction_summaries(db, [comment.id], me_id)
    resolved_by = (
        await users_by_id(db, {comment.resolved_by_id})
        if comment.resolved_by_id is not None
        else {}
    )
    return comment_read(
        comment,
        author,
        resolved_by=resolved_by.get(comment.resolved_by_id) if comment.resolved_by_id else None,
        reactions=reactions.get(comment.id, []),
    )
