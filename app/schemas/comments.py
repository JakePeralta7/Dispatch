"""Comment models.

Editor JSON is the source of truth; the server derives body_text from it and
never trusts client-sent text. body_json=None (an empty editor) derives to "".

Collaboration fields are server-computed: replies carry parent_comment_id,
resolution carries resolved_at/resolved_by, and reactions are aggregated per
emoji with the caller's own reaction flagged.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints

from app.models import Comment, User
from app.schemas.users import UserRef, user_ref

# '/' is excluded: the emoji is a URL path segment on the remove route, so a
# slash-bearing reaction could be added but never deleted.
ReactionEmoji = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=32, pattern=r"^[^/]+$"),
]


class CommentCreate(BaseModel):
    body_json: dict[str, object] | None = None
    parent_comment_id: int | None = None


class CommentPatch(BaseModel):
    body_json: dict[str, object] | None = None


class CommentReactionCreate(BaseModel):
    emoji: Annotated[
        ReactionEmoji,
        Field(description="Emoji to react with (1-32 characters, no '/')."),
    ]


class CommentReactionRead(BaseModel):
    emoji: str
    count: int
    reacted_by_me: bool


class CommentRead(BaseModel):
    id: int
    #: Exactly one target is set: a task or a project status update.
    task_id: int | None
    status_update_id: int | None = None
    author_id: int
    author: UserRef
    parent_comment_id: int | None
    body_json: dict[str, object] | None
    body_text: str
    edited_at: datetime | None
    resolved_at: datetime | None
    resolved_by_id: int | None
    resolved_by: UserRef | None
    reactions: list[CommentReactionRead]
    created_at: datetime
    updated_at: datetime


def comment_read(
    comment: Comment,
    author: User,
    *,
    resolved_by: User | None = None,
    reactions: list[CommentReactionRead] | None = None,
) -> CommentRead:
    return CommentRead(
        id=comment.id,
        task_id=comment.task_id,
        status_update_id=comment.status_update_id,
        author_id=comment.author_id,
        author=user_ref(author),
        parent_comment_id=comment.parent_comment_id,
        body_json=comment.body_json,
        body_text=comment.body_text or "",
        edited_at=comment.edited_at,
        resolved_at=comment.resolved_at,
        resolved_by_id=comment.resolved_by_id,
        resolved_by=user_ref(resolved_by) if resolved_by is not None else None,
        reactions=reactions or [],
        created_at=comment.created_at,
        updated_at=comment.updated_at,
    )
