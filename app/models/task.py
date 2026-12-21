"""Task domain: tasks, per-project key sequence, tags, watchers, relations."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    false,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.base import (
    TASK_PRIORITIES,
    TASK_RELATIONS,
    SoftDeleteMixin,
    TimestampMixin,
    enum_check,
)


class Task(TimestampMixin, SoftDeleteMixin, Base):
    """A task/subtask with a human key (``PREFIX-number``) and fractional order.

    ``workspace_id`` is denormalised from the project for workspace-scoped
    queries (My Tasks). ``version`` is the optimistic-concurrency counter.
    ``description_json`` is the Lexical source of truth and
    ``description_text`` the server-derived plain text (``app.editor_text``).
    Subtasks are same-table rows with ``parent_task_id`` set (depth 1).
    """

    __tablename__ = "task"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("project.id", ondelete="CASCADE"), nullable=False
    )
    workspace_id: Mapped[int] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), nullable=False
    )
    board_id: Mapped[int | None] = mapped_column(ForeignKey("board.id"))
    status_id: Mapped[int] = mapped_column(ForeignKey("task_status.id"), nullable=False)
    parent_task_id: Mapped[int | None] = mapped_column(ForeignKey("task.id"))
    task_number: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    description_json: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    description_text: Mapped[str | None] = mapped_column(Text)
    priority: Mapped[str] = mapped_column(
        String(16), nullable=False, default="none", server_default="none"
    )
    assignee_id: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    creator_id: Mapped[int] = mapped_column(ForeignKey("user.id"), nullable=False)
    due_date: Mapped[date | None] = mapped_column(Date)
    start_date: Mapped[date | None] = mapped_column(Date)
    estimate: Mapped[int | None] = mapped_column(Integer)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Per-task due-soon lead in minutes: NULL uses the instance default,
    # 0 disables due-soon reminders for this task. Overdue reminders are
    # governed by the instance setting.
    reminder_lead_minutes: Mapped[int | None] = mapped_column(Integer)
    position_key: Mapped[str] = mapped_column(Text, nullable=False)
    version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    custom_fields: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    #: A milestone marks a checkpoint rather than a unit of work; it must
    #: carry a due date (validated by the task service, not the database).
    is_milestone: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    # Maintained by the BEFORE INSERT/UPDATE trigger from migration 0003
    # (title weight A, description_text weight B); ORM code never writes it.
    search_vector: Mapped[str | None] = mapped_column(TSVECTOR)

    __table_args__ = (
        UniqueConstraint("project_id", "task_number", name="uq_task_project_number"),
        CheckConstraint(enum_check("priority", TASK_PRIORITIES), name="priority"),
        CheckConstraint(
            "reminder_lead_minutes IS NULL OR "
            "(reminder_lead_minutes >= 0 AND reminder_lead_minutes <= 10080)",
            name="reminder_lead_range",
        ),
        Index(
            "ix_task_project_status_position",
            "project_id",
            "status_id",
            "position_key",
        ),
        Index("ix_task_assignee_id", "assignee_id"),
        Index("ix_task_workspace_assignee", "workspace_id", "assignee_id"),
        Index("ix_task_search_vector", "search_vector", postgresql_using="gin"),
        # Filter/sort parity (EAB-87): project-scoped list predicates.
        Index("ix_task_project_priority", "project_id", "priority"),
        Index("ix_task_project_due_date", "project_id", "due_date"),
        Index("ix_task_project_creator", "project_id", "creator_id"),
        # Milestone filters (EAB-94).
        Index("ix_task_project_milestone", "project_id", "is_milestone"),
        # Dashboard completion reports (EAB-96): only completed rows matter.
        Index(
            "ix_task_project_completed_at",
            "project_id",
            "completed_at",
            postgresql_where=text("completed_at IS NOT NULL"),
        ),
        # Workload/capacity planning (E20): open, non-deleted tasks by
        # workspace and due date across a workload date range.
        Index(
            "ix_task_workspace_due_open",
            "workspace_id",
            "due_date",
            postgresql_where=text("completed_at IS NULL AND deleted_at IS NULL"),
        ),
    )


class TaskAssignee(TimestampMixin, Base):
    """Task <-> user assignment (E17), with one primary row per task.

    The primary row mirrors the legacy ``Task.assignee_id`` column, which
    stays the API-compatible "primary assignee" field. Co-assignees are
    ordinary rows. A partial unique index guarantees at most one primary row
    per task; the service layer keeps "exactly one primary when any row
    exists" and never leaves a non-empty set without a primary.
    """

    __tablename__ = "task_assignee"

    task_id: Mapped[int] = mapped_column(
        ForeignKey("task.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"), primary_key=True
    )
    is_primary: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )

    __table_args__ = (
        # The composite PK leads with task_id; "assigned to me" fans out from
        # the user, so it needs its own user-first index.
        Index("ix_task_assignee_user_task", "user_id", "task_id"),
        Index(
            "uq_task_assignee_primary",
            "task_id",
            unique=True,
            postgresql_where=text("is_primary"),
        ),
    )


class ProjectTaskSequence(TimestampMixin, Base):
    """Per-project counter for task numbers; allocated with a row lock (Task 5)."""

    __tablename__ = "project_task_sequence"

    project_id: Mapped[int] = mapped_column(
        ForeignKey("project.id", ondelete="CASCADE"), primary_key=True
    )
    next_number: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )


class Tag(TimestampMixin, Base):
    """A workspace-scoped label tasks can carry."""

    __tablename__ = "tag"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(50), nullable=False)
    color: Mapped[str | None] = mapped_column(String(20))

    __table_args__ = (
        UniqueConstraint("workspace_id", "name", name="uq_tag_workspace_name"),
        Index("ix_tag_workspace_id", "workspace_id"),
    )


class TaskTag(TimestampMixin, Base):
    """Task <-> tag association."""

    __tablename__ = "task_tag"

    task_id: Mapped[int] = mapped_column(
        ForeignKey("task.id", ondelete="CASCADE"), primary_key=True
    )
    tag_id: Mapped[int] = mapped_column(ForeignKey("tag.id", ondelete="CASCADE"), primary_key=True)


class TaskWatcher(TimestampMixin, Base):
    """Users watching a task (feeds the inbox)."""

    __tablename__ = "task_watcher"

    task_id: Mapped[int] = mapped_column(
        ForeignKey("task.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"), primary_key=True
    )

    # The composite PK leads with task_id; watcher filters are user-first.
    __table_args__ = (Index("ix_task_watcher_user_task", "user_id", "task_id"),)


class TaskRelation(TimestampMixin, Base):
    """A directional link between tasks.

    Only ``blocks`` is stored directionally (``task_id`` blocks
    ``related_task_id``); ``blocked_by`` is its inverse read. ``related`` is
    symmetric in meaning but stored once in the direction it was created.
    """

    __tablename__ = "task_relation"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("task.id", ondelete="CASCADE"), nullable=False)
    related_task_id: Mapped[int] = mapped_column(
        ForeignKey("task.id", ondelete="CASCADE"), nullable=False
    )
    relation: Mapped[str] = mapped_column(String(16), nullable=False)

    __table_args__ = (
        UniqueConstraint("task_id", "related_task_id", "relation", name="uq_task_relation_triple"),
        CheckConstraint(enum_check("relation", TASK_RELATIONS), name="relation"),
        CheckConstraint("task_id <> related_task_id", name="no_self_relation"),
        Index("ix_task_relation_related_task_id", "related_task_id"),
    )
