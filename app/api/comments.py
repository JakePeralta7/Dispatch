"""Task comments: thread reads and author-owned writes.

Visibility resolves through the parent task's project (invisible -> 404);
posting needs member+ and editing/deleting is restricted to the author
(viewers stay read-only). Activity rows are written in the caller's
transaction and published strictly after commit through the task engine's
publish helper, so comment writes behave exactly like task writes. The
activity changes payload carries only the comment id -- never body content.
"""

from __future__ import annotations

from fastapi import APIRouter, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.activity import record_activity
from app.api.deps import Caller, DbSession
from app.api.errors import forbidden, not_found, validation_error
from app.api.schemas.comments import CommentCreate, CommentPatch, CommentRead, comment_read
from app.api.schemas.common import Items
from app.editor_text import derive_text
from app.models import Comment, Project, Task, User, utcnow
from app.services.authz import has_role
from app.services.tasks import publish_activity_row, resolve_task

router = APIRouter(tags=["comments"])


def _derive_body(document: dict[str, object] | None) -> str:
    try:
        return derive_text(document)
    except ValueError:
        raise validation_error(
            "invalid_editor_json",
            "The editor document is invalid.",
            "body_json",
            "Send a valid editor document with an object root.",
        ) from None


async def _authors(db: AsyncSession, comments: list[Comment]) -> dict[int, User]:
    ids = {comment.author_id for comment in comments}
    if not ids:
        return {}
    users = (await db.scalars(select(User).where(User.id.in_(ids)))).all()
    return {user.id: user for user in users}


async def _resolve_comment(
    db: AsyncSession, user: User, comment_id: int
) -> tuple[Comment, Task, Project, str]:
    """Live comment plus its task/project/role; invisible or deleted is 404."""
    comment = await db.get(Comment, comment_id)
    if comment is None or comment.deleted_at is not None:
        raise not_found("Comment")
    task, project, role = await resolve_task(db, user, comment.task_id)
    return comment, task, project, role


def _require_author(comment: Comment, user: User, role: str) -> None:
    """Author-only gate: non-authors and viewers cannot edit or delete."""
    if comment.author_id != user.id or not has_role(role, "member"):
        raise forbidden()


@router.get("/tasks/{task_id}/comments", response_model=Items[CommentRead])
async def list_comments(task_id: int, db: DbSession, current: Caller) -> Items[CommentRead]:
    """Comment thread for one task (viewer+), oldest first, deleted excluded."""
    task, _project, _role = await resolve_task(db, current.user, task_id)
    comments = list(
        (
            await db.scalars(
                select(Comment)
                .where(Comment.task_id == task.id, Comment.deleted_at.is_(None))
                .order_by(Comment.created_at, Comment.id)
            )
        ).all()
    )
    author_map = await _authors(db, comments)
    return Items(
        items=[comment_read(comment, author_map[comment.author_id]) for comment in comments]
    )


@router.post("/tasks/{task_id}/comments", response_model=CommentRead, status_code=201)
async def create_comment(
    task_id: int, payload: CommentCreate, db: DbSession, current: Caller
) -> CommentRead:
    """Post a comment (member+); body_text is derived server-side."""
    task, _project, _role = await resolve_task(db, current.user, task_id, minimum="member")
    comment = Comment(
        task_id=task.id,
        author_id=current.user.id,
        body_json=payload.body_json,
        body_text=_derive_body(payload.body_json),
    )
    db.add(comment)
    await db.flush()
    row = await record_activity(
        db,
        workspace_id=task.workspace_id,
        project_id=task.project_id,
        task_id=task.id,
        actor_id=current.user.id,
        verb="comment.added",
        changes={"comment_id": comment.id},
    )
    await db.commit()
    await publish_activity_row(row)
    return comment_read(comment, current.user)


@router.patch("/comments/{comment_id}", response_model=CommentRead)
async def update_comment(
    comment_id: int, payload: CommentPatch, db: DbSession, current: Caller
) -> CommentRead:
    """Replace a comment body (author only, member+); stamps edited_at."""
    comment, task, _project, role = await _resolve_comment(db, current.user, comment_id)
    _require_author(comment, current.user, role)
    body_text = _derive_body(payload.body_json)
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
    row = await record_activity(
        db,
        workspace_id=task.workspace_id,
        project_id=task.project_id,
        task_id=task.id,
        actor_id=current.user.id,
        verb="comment.edited",
        changes={"comment_id": comment.id},
    )
    await db.commit()
    await publish_activity_row(row)
    await db.refresh(comment)
    return comment_read(comment, current.user)


@router.delete("/comments/{comment_id}", status_code=204)
async def delete_comment(comment_id: int, db: DbSession, current: Caller) -> Response:
    """Soft-delete a comment (author only, member+)."""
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
    locked.deleted_at = utcnow()
    row = await record_activity(
        db,
        workspace_id=task.workspace_id,
        project_id=task.project_id,
        task_id=task.id,
        actor_id=current.user.id,
        verb="comment.deleted",
        changes={"comment_id": comment.id},
    )
    await db.commit()
    await publish_activity_row(row)
    return Response(status_code=204)
