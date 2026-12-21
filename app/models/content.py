"""Task content and history: comments, attachments, append-only activity log."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.base import SoftDeleteMixin, TimestampMixin


class Comment(TimestampMixin, SoftDeleteMixin, Base):
    """A discussion comment: Lexical JSON plus its derived plain text.

    A comment targets exactly one object: a task (``task_id``) or a project
    status update (``status_update_id``, EAB-98), enforced by a CHECK. The
    status-update target reuses the whole collaboration surface -- mentions,
    reactions, replies and resolution -- instead of a parallel table.

    Replies are one level deep: ``parent_comment_id`` points at a top-level
    comment and a reply can never itself be a parent. ``resolved_at`` /
    ``resolved_by_id`` close a thread (the UI filters on them; resolved state
    lives on the top-level comment).
    """

    __tablename__ = "comment"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[int | None] = mapped_column(ForeignKey("task.id", ondelete="CASCADE"))
    status_update_id: Mapped[int | None] = mapped_column(
        ForeignKey("project_status_update.id", ondelete="CASCADE")
    )
    author_id: Mapped[int] = mapped_column(ForeignKey("user.id"), nullable=False)
    parent_comment_id: Mapped[int | None] = mapped_column(
        ForeignKey("comment.id", ondelete="CASCADE")
    )
    body_json: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    body_text: Mapped[str] = mapped_column(Text, nullable=False)
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_by_id: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    # Maintained by the BEFORE INSERT/UPDATE trigger from migration 0003
    # (body_text weight A); ORM code never writes it.
    search_vector: Mapped[str | None] = mapped_column(TSVECTOR)

    __table_args__ = (
        CheckConstraint("num_nonnulls(task_id, status_update_id) = 1", name="single_target"),
        Index("ix_comment_task_id", "task_id"),
        Index("ix_comment_status_update_id", "status_update_id"),
        Index("ix_comment_parent_comment_id", "parent_comment_id"),
        Index("ix_comment_search_vector", "search_vector", postgresql_using="gin"),
    )


class CommentReaction(TimestampMixin, Base):
    """One emoji reaction by one user on one comment (unique triple)."""

    __tablename__ = "comment_reaction"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    comment_id: Mapped[int] = mapped_column(
        ForeignKey("comment.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[int] = mapped_column(ForeignKey("user.id", ondelete="CASCADE"), nullable=False)
    emoji: Mapped[str] = mapped_column(String(32), nullable=False)

    __table_args__ = (
        UniqueConstraint("comment_id", "user_id", "emoji", name="uq_comment_reaction_triple"),
        Index("ix_comment_reaction_comment_id", "comment_id"),
    )


class CommentMention(TimestampMixin, Base):
    """A resolved @mention: comment -> user (unique pair).

    Written only for users who can already see the task's project, so the
    inbox can surface the comment without leaking anything.
    """

    __tablename__ = "comment_mention"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    comment_id: Mapped[int] = mapped_column(
        ForeignKey("comment.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[int] = mapped_column(ForeignKey("user.id", ondelete="CASCADE"), nullable=False)

    __table_args__ = (
        UniqueConstraint("comment_id", "user_id", name="uq_comment_mention_pair"),
        Index("ix_comment_mention_user_id", "user_id"),
    )


class Attachment(TimestampMixin, SoftDeleteMixin, Base):
    """File metadata for an object in the storage backend (bytes land later).

    ``storage_key`` is null while no object exists (URL-only/deferred states)
    and unique once stored. Soft delete keeps the row for audit; Task 13 sweeps
    orphaned objects.
    """

    __tablename__ = "attachment"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("task.id", ondelete="CASCADE"), nullable=False)
    comment_id: Mapped[int | None] = mapped_column(ForeignKey("comment.id"))
    uploaded_by: Mapped[int] = mapped_column(ForeignKey("user.id"), nullable=False)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(100), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    storage_key: Mapped[str | None] = mapped_column(String(500))

    __table_args__ = (
        UniqueConstraint("storage_key", name="uq_attachment_storage_key"),
        Index("ix_attachment_task_id", "task_id"),
    )


class ActivityEvent(TimestampMixin, Base):
    """Append-only activity log; ``id`` is the monotonic realtime resync cursor.

    Rows are never updated by the application (``updated_at`` comes
    from the shared timestamp mixin but stays equal to ``created_at``)
    and are deleted only by the finite-retention sweep after the horizon
    (``app.retention``, default 90 days). Actor NULL means a
    system/CLI action. ``changes`` never carries editor content.
    """

    __tablename__ = "activity_event"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # Nullable (migration 0002): system events such as the CLI's
    # ``setup.admin_created`` have no workspace yet. Business events always
    # carry one.
    workspace_id: Mapped[int | None] = mapped_column(ForeignKey("workspace.id"))
    project_id: Mapped[int | None] = mapped_column(ForeignKey("project.id"))
    task_id: Mapped[int | None] = mapped_column(ForeignKey("task.id"))
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    verb: Mapped[str] = mapped_column(Text, nullable=False)
    changes: Mapped[dict[str, object] | None] = mapped_column(JSONB)

    __table_args__ = (
        Index("ix_activity_project_id_id", "project_id", "id"),
        Index("ix_activity_task_id_id", "task_id", "id"),
    )
