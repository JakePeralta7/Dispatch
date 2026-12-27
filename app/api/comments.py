"""Task comments: threads, replies, reactions, resolution and mentions.

Visibility resolves through the parent task's project (invisible -> 404);
posting/reactions/resolution need member+ and editing/deleting is restricted
to the author (viewers stay read-only). Activity rows are written in the
caller's transaction and published strictly after commit through the task
engine's publish helper, so comment writes behave exactly like task writes.
The activity changes payload carries only comment metadata -- never body
content.

Mentions are plain `@username` tokens in the derived text, resolved server-side
against users who can already see the project (project members, workspace
admins, instance admins). Resolved mentions land in `comment_mention`, which
the derived inbox consults; email delivery is deferred to E06.
"""

from __future__ import annotations

from fastapi import APIRouter, Query, Response
from sqlalchemy import delete, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.activity import record_activity
from app.api.deps import Caller, DbSession
from app.editor_text import derive_text_or_422
from app.errors import forbidden, not_found, validation_error
from app.models import Comment, CommentReaction, Project, Task, User, utcnow
from app.schemas.comments import (
    CommentCreate,
    CommentPatch,
    CommentReactionCreate,
    CommentReactionRead,
    CommentRead,
    comment_read,
)
from app.schemas.common import Items
from app.services.authz import has_role
from app.services.comments import (
    one_comment_read,
    reaction_summaries,
    record_mention_activity,
    sync_mentions,
)
from app.services.notifications import (
    notify_mentions,
    notify_task_event,
    task_key,
)
from app.services.pagination import MAX_PAGE_SIZE
from app.services.tasks import publish_activity_row, resolve_task
from app.services.users import users_by_id

router = APIRouter(tags=["comments"])


async def _resolve_comment(
    db: AsyncSession, user: User, comment_id: int
) -> tuple[Comment, Task, Project, str]:
    """Live comment plus its task/project/role; invisible or deleted is 404."""
    comment = await db.get(Comment, comment_id)
    if comment is None or comment.deleted_at is not None:
        raise not_found("Comment")
    if comment.task_id is None:
        # A status-update comment is not a task comment: these routes answer
        # exactly like a missing id (uniform 404), never an assertion or an
        # existence oracle before project visibility is resolved.
        raise not_found("Comment")
    task, project, role = await resolve_task(db, user, comment.task_id)
    return comment, task, project, role


def _require_author(comment: Comment, user: User, role: str) -> None:
    """Author-only gate: non-authors and read-only viewers cannot edit/delete.

    A commenter (the guest comment grant) may manage their own comment, but
    never someone else's.
    """
    if comment.author_id != user.id or not has_role(role, "commenter"):
        raise forbidden()


@router.get("/tasks/{task_id}/comments", response_model=Items[CommentRead])
async def list_comments(
    task_id: int,
    db: DbSession,
    current: Caller,
    resolved: bool | None = Query(
        default=None,
        description="Filter top-level threads by resolved state (replies follow their thread).",
    ),
    limit: int | None = Query(default=None, ge=1),
    offset: int = Query(default=0, ge=0),
) -> Items[CommentRead]:
    """Comment thread for one task (viewer+), oldest first, deleted excluded.

    ``resolved`` filters top-level threads by resolution state (replies follow
    their thread); optional ``limit`` (capped at the shared page size) and
    ``offset`` page the filtered thread, defaulting to the whole thread.
    """
    task, _project, _role = await resolve_task(db, current.user, task_id)
    stmt = (
        select(Comment)
        .where(Comment.task_id == task.id, Comment.deleted_at.is_(None))
        .order_by(Comment.created_at, Comment.id)
    )
    if resolved is not None:
        thread_ids = (
            select(Comment.id)
            .where(
                Comment.task_id == task.id,
                Comment.deleted_at.is_(None),
                Comment.parent_comment_id.is_(None),
            )
            .where(Comment.resolved_at.is_not(None) if resolved else Comment.resolved_at.is_(None))
        )
        stmt = stmt.where(
            or_(Comment.id.in_(thread_ids), Comment.parent_comment_id.in_(thread_ids))
        )
    stmt = stmt.offset(offset)
    if limit is not None:
        stmt = stmt.limit(min(limit, MAX_PAGE_SIZE))
    comments = list((await db.scalars(stmt)).all())
    author_map = await users_by_id(db, (comment.author_id for comment in comments))
    reaction_map = await reaction_summaries(
        db, [comment.id for comment in comments], current.user.id
    )
    resolver_map = await users_by_id(
        db, {comment.resolved_by_id for comment in comments if comment.resolved_by_id is not None}
    )
    return Items(
        items=[
            comment_read(
                comment,
                author_map[comment.author_id],
                resolved_by=resolver_map.get(comment.resolved_by_id)
                if comment.resolved_by_id is not None
                else None,
                reactions=reaction_map.get(comment.id, []),
            )
            for comment in comments
        ]
    )


@router.post("/tasks/{task_id}/comments", response_model=CommentRead, status_code=201)
async def create_comment(
    task_id: int, payload: CommentCreate, db: DbSession, current: Caller
) -> CommentRead:
    """Post a comment or one-level reply (commenter+); body_text is derived server-side."""
    task, project, _role = await resolve_task(db, current.user, task_id, minimum="commenter")
    if payload.parent_comment_id is not None:
        parent = await db.get(Comment, payload.parent_comment_id)
        if parent is None or parent.deleted_at is not None or parent.task_id != task.id:
            raise validation_error(
                "invalid_parent_comment",
                "That comment does not belong to this task.",
                "parent_comment_id",
                "Reply to a live comment on the same task.",
            )
        if parent.parent_comment_id is not None:
            raise validation_error(
                "reply_depth",
                "Replies are one level deep.",
                "parent_comment_id",
                "Reply to the top-level comment instead.",
            )
    body_text = derive_text_or_422(payload.body_json, "body_json")
    comment = Comment(
        task_id=task.id,
        author_id=current.user.id,
        parent_comment_id=payload.parent_comment_id,
        body_json=payload.body_json,
        body_text=body_text,
    )
    db.add(comment)
    await db.flush()
    newly_mentioned = await sync_mentions(db, comment, project, current.user, body_text)
    row = await record_activity(
        db,
        workspace_id=task.workspace_id,
        project_id=task.project_id,
        task_id=task.id,
        actor_id=current.user.id,
        verb="comment.added",
        changes={"comment_id": comment.id},
    )
    mention_row = await record_mention_activity(
        db,
        workspace_id=task.workspace_id,
        project_id=task.project_id,
        task_id=task.id,
        status_update_id=None,
        comment_id=comment.id,
        actor_id=current.user.id,
        users=newly_mentioned,
    )
    key = task_key(project, task)
    if newly_mentioned:
        await notify_mentions(
            db,
            task=task,
            project=project,
            actor=current.user,
            mentioned=newly_mentioned,
            activity_id=mention_row.id if mention_row is not None else None,
            excerpt=body_text,
        )
    await notify_task_event(
        db,
        task=task,
        project=project,
        actor=current.user,
        type="comment",
        title=f"{current.user.display_name} commented on {key}",
        body=body_text,
        activity_id=row.id,
        exclude_user_ids=[user.id for user in newly_mentioned],
        payload={"comment_excerpt": " ".join(body_text.split())[:400]},
    )
    await db.commit()
    await publish_activity_row(db, row)
    if mention_row is not None:
        await publish_activity_row(db, mention_row)
    await db.refresh(comment)
    return await one_comment_read(db, comment, current.user, current.user.id)


@router.patch("/comments/{comment_id}", response_model=CommentRead)
async def update_comment(
    comment_id: int, payload: CommentPatch, db: DbSession, current: Caller
) -> CommentRead:
    """Replace a comment body (author only, member+); stamps edited_at."""
    comment, task, project, role = await _resolve_comment(db, current.user, comment_id)
    _require_author(comment, current.user, role)
    body_text = derive_text_or_422(payload.body_json, "body_json")
    locked = await db.scalar(
        select(Comment)
        .where(Comment.id == comment.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked is None or locked.deleted_at is not None:
        raise not_found("Comment")
    comment = locked
    comment.body_json = payload.body_json
    comment.body_text = body_text
    comment.edited_at = utcnow()
    newly_mentioned = await sync_mentions(db, comment, project, current.user, body_text)
    row = await record_activity(
        db,
        workspace_id=task.workspace_id,
        project_id=task.project_id,
        task_id=task.id,
        actor_id=current.user.id,
        verb="comment.edited",
        changes={"comment_id": comment.id},
    )
    mention_row = await record_mention_activity(
        db,
        workspace_id=task.workspace_id,
        project_id=task.project_id,
        task_id=task.id,
        status_update_id=None,
        comment_id=comment.id,
        actor_id=current.user.id,
        users=newly_mentioned,
    )
    if newly_mentioned:
        # A mention added by editing notifies exactly like a new one.
        await notify_mentions(
            db,
            task=task,
            project=project,
            actor=current.user,
            mentioned=newly_mentioned,
            activity_id=mention_row.id if mention_row is not None else None,
            excerpt=body_text,
        )
    await db.commit()
    await publish_activity_row(db, row)
    if mention_row is not None:
        await publish_activity_row(db, mention_row)
    await db.refresh(comment)
    return await one_comment_read(db, comment, current.user, current.user.id)


@router.delete("/comments/{comment_id}", status_code=204)
async def delete_comment(comment_id: int, db: DbSession, current: Caller) -> Response:
    """Soft-delete a comment and its replies (author only, member+)."""
    comment, task, _project, role = await _resolve_comment(db, current.user, comment_id)
    _require_author(comment, current.user, role)
    locked = await db.scalar(
        select(Comment)
        .where(Comment.id == comment.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked is None or locked.deleted_at is not None:
        raise not_found("Comment")
    now = utcnow()
    locked.deleted_at = now
    doomed = [locked]
    replies = (
        await db.scalars(
            select(Comment)
            .where(Comment.parent_comment_id == locked.id, Comment.deleted_at.is_(None))
            .with_for_update()
        )
    ).all()
    for reply in replies:
        reply.deleted_at = now
        doomed.append(reply)
    rows = []
    for doomed_comment in doomed:
        rows.append(
            await record_activity(
                db,
                workspace_id=task.workspace_id,
                project_id=task.project_id,
                task_id=task.id,
                actor_id=current.user.id,
                verb="comment.deleted",
                changes={"comment_id": doomed_comment.id},
            )
        )
    await db.commit()
    for row in rows:
        await publish_activity_row(db, row)
    return Response(status_code=204)


@router.post(
    "/comments/{comment_id}/reactions",
    response_model=CommentReactionRead,
    status_code=201,
)
async def add_reaction(
    comment_id: int, payload: CommentReactionCreate, db: DbSession, current: Caller
) -> CommentReactionRead:
    """React to a comment (member+); the same emoji twice is idempotent."""
    comment, _task, _project, role = await _resolve_comment(db, current.user, comment_id)
    if not has_role(role, "member"):
        raise forbidden()
    await db.execute(
        pg_insert(CommentReaction)
        .values(comment_id=comment.id, user_id=current.user.id, emoji=payload.emoji)
        .on_conflict_do_nothing(constraint="uq_comment_reaction_triple")
    )
    await db.commit()
    count = await db.scalar(
        select(func.count())
        .select_from(CommentReaction)
        .where(CommentReaction.comment_id == comment.id, CommentReaction.emoji == payload.emoji)
    )
    return CommentReactionRead(emoji=payload.emoji, count=int(count or 0), reacted_by_me=True)


@router.delete("/comments/{comment_id}/reactions/{emoji}", status_code=204)
async def remove_reaction(comment_id: int, emoji: str, db: DbSession, current: Caller) -> Response:
    """Remove the caller's reaction (member+); absent is still 204."""
    comment, _task, _project, role = await _resolve_comment(db, current.user, comment_id)
    if not has_role(role, "member"):
        raise forbidden()
    emoji = emoji.strip()
    if not emoji or len(emoji) > 32 or "/" in emoji:
        raise validation_error(
            "invalid_emoji",
            "Reactions are 1-32 characters and cannot contain '/'.",
            "emoji",
            "Use the same emoji that was added.",
        )
    await db.execute(
        delete(CommentReaction).where(
            CommentReaction.comment_id == comment.id,
            CommentReaction.user_id == current.user.id,
            CommentReaction.emoji == emoji,
        )
    )
    await db.commit()
    return Response(status_code=204)


async def _set_resolved(
    db: AsyncSession, current: Caller, comment_id: int, resolved: bool
) -> CommentRead:
    comment, task, _project, role = await _resolve_comment(db, current.user, comment_id)
    if not has_role(role, "member"):
        raise forbidden()
    if comment.parent_comment_id is not None:
        raise validation_error(
            "invalid_comment",
            "Only top-level comments can be resolved.",
            "comment_id",
            "Resolve the thread's top-level comment instead.",
        )
    locked = await db.scalar(
        select(Comment)
        .where(Comment.id == comment.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked is None or locked.deleted_at is not None:
        raise not_found("Comment")
    comment = locked
    if resolved:
        comment.resolved_at = utcnow()
        comment.resolved_by_id = current.user.id
        verb = "comment.resolved"
    else:
        comment.resolved_at = None
        comment.resolved_by_id = None
        verb = "comment.unresolved"
    row = await record_activity(
        db,
        workspace_id=task.workspace_id,
        project_id=task.project_id,
        task_id=task.id,
        actor_id=current.user.id,
        verb=verb,
        changes={"comment_id": comment.id},
    )
    await db.commit()
    await publish_activity_row(db, row)
    await db.refresh(comment)
    # Resolve is member+, not author-only: the response must describe the
    # comment's real author, not the member who clicked resolve.
    author = (await users_by_id(db, {comment.author_id}))[comment.author_id]
    return await one_comment_read(db, comment, author, current.user.id)


@router.post("/comments/{comment_id}/resolve", response_model=CommentRead)
async def resolve_comment(comment_id: int, db: DbSession, current: Caller) -> CommentRead:
    """Resolve a top-level comment thread (member+), stamping actor and time."""
    return await _set_resolved(db, current, comment_id, True)


@router.post("/comments/{comment_id}/unresolve", response_model=CommentRead)
async def unresolve_comment(comment_id: int, db: DbSession, current: Caller) -> CommentRead:
    """Reopen a resolved comment thread (member+), clearing actor and time."""
    return await _set_resolved(db, current, comment_id, False)
