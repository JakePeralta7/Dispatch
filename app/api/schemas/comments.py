"""Comment models."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel

from app.api.schemas.users import UserRef, user_ref
from app.models import Comment, User

# Editor JSON is the source of truth; the server derives body_text from it
# and never trusts client-sent text. body_json=None (an empty editor)
# derives to "".


class CommentCreate(BaseModel):
    body_json: dict[str, object] | None = None


class CommentPatch(BaseModel):
    body_json: dict[str, object] | None = None


class CommentRead(BaseModel):
    id: int
    task_id: int
    author_id: int
    author: UserRef
    body_json: dict[str, object] | None
    body_text: str
    edited_at: datetime | None
    created_at: datetime
    updated_at: datetime


def comment_read(comment: Comment, author: User) -> CommentRead:
    return CommentRead(
        id=comment.id,
        task_id=comment.task_id,
        author_id=comment.author_id,
        author=user_ref(author),
        body_json=comment.body_json,
        body_text=comment.body_text or "",
        edited_at=comment.edited_at,
        created_at=comment.created_at,
        updated_at=comment.updated_at,
    )
