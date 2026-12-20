"""Scheduler, recurrence and reminder persistence.

Three concerns share one module because they form one lifecycle:

* ``scheduler_job`` -- the durable work queue the advisory-lock scheduler
  claims from (``SKIP LOCKED``), with attempts, backoff state, dead-letter
  tracking and a nullable unique idempotency key so enqueueing the same unit
  of work twice is a no-op.
* ``task_recurrence`` -- the rule that follows a recurring task series
  (one row per series, moved to each generated successor) plus
  ``task_recurrence_occurrence``, the append-only ledger whose unique
  `(recurrence_id, source_task_id)` constraint proves a given task can only
  ever materialise one successor.
* ``task_reminder`` -- the sent-reminder ledger (unique task/kind/due-date)
  so due-soon and overdue reminders reach the inbox exactly once even when a
  job is retried.

Rows are never hard-deleted by user actions except through their owning
entity (a deleted task cascades its recurrence and reminder ledger); the
scheduler job table keeps succeeded/dead-letter history for admin
visibility.
"""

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
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.base import (
    RECURRENCE_FREQUENCIES,
    REMINDER_KINDS,
    SCHEDULER_JOB_STATUSES,
    TimestampMixin,
    enum_check,
)


class TaskRecurrence(TimestampMixin, Base):
    """One recurrence rule per task series, carried by the live occurrence.

    ``task_id`` is unique and moves to each generated successor inside the
    completion transaction, so exactly one live task owns the rule. The
    structured columns are the canonical form; ``rrule`` text is parsed into
    them at the API boundary (a documented subset of RFC 5545).
    """

    __tablename__ = "task_recurrence"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("project.id", ondelete="CASCADE"), nullable=False
    )
    task_id: Mapped[int] = mapped_column(ForeignKey("task.id", ondelete="CASCADE"), nullable=False)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("user.id", ondelete="SET NULL"))
    freq: Mapped[str] = mapped_column(String(16), nullable=False)
    interval: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    weekdays: Mapped[list[int] | None] = mapped_column(JSONB)
    month_days: Mapped[list[int] | None] = mapped_column(JSONB)
    until_date: Mapped[date | None] = mapped_column(Date)
    timezone: Mapped[str] = mapped_column(
        String(64), nullable=False, default="UTC", server_default="UTC"
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    last_generated_task_id: Mapped[int | None] = mapped_column(Integer)
    version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )

    __table_args__ = (
        UniqueConstraint("task_id", name="uq_task_recurrence_task_id"),
        CheckConstraint(enum_check("freq", RECURRENCE_FREQUENCIES), name="freq"),
        CheckConstraint("interval >= 1", name="interval_positive"),
        Index("ix_task_recurrence_project_id", "project_id"),
    )


class TaskRecurrenceOccurrence(TimestampMixin, Base):
    """Append-only proof that a source task already generated its successor.

    ``source_task_id``/``generated_task_id`` deliberately have no foreign key:
    deleting either task must not erase the ledger and let a retried
    completion create a duplicate.
    """

    __tablename__ = "task_recurrence_occurrence"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    recurrence_id: Mapped[int] = mapped_column(
        ForeignKey("task_recurrence.id", ondelete="CASCADE"), nullable=False
    )
    source_task_id: Mapped[int] = mapped_column(Integer, nullable=False)
    generated_task_id: Mapped[int | None] = mapped_column(Integer)
    occurrence_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "recurrence_id",
            "source_task_id",
            name="uq_task_recurrence_occurrence_source",
        ),
        Index("ix_task_recurrence_occurrence_generated", "generated_task_id"),
    )


class SchedulerJob(TimestampMixin, Base):
    """Durable unit of scheduler work with retry and dead-letter state.

    ``idempotency_key`` is nullable and unique: reminder enqueues use it so
    a scan that runs twice cannot create two deliveries for the same
    (task, kind, due date). ``status`` moves pending -> running ->
    succeeded|failed (retryable) -> dead_letter after ``max_attempts``.
    ``payload`` never carries secrets.
    """

    __tablename__ = "scheduler_job"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(50), nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="pending", server_default="pending"
    )
    run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    payload: Mapped[dict[str, object]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(200))
    attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    max_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=5, server_default=text("5")
    )
    last_error: Mapped[str | None] = mapped_column(Text)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    locked_by: Mapped[str | None] = mapped_column(String(100))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_scheduler_job_idempotency_key"),
        CheckConstraint(enum_check("status", SCHEDULER_JOB_STATUSES), name="status"),
        CheckConstraint("attempts >= 0", name="attempts_nonnegative"),
        CheckConstraint("max_attempts >= 1", name="max_attempts_positive"),
        Index("ix_scheduler_job_status_run_at", "status", "run_at"),
        Index("ix_scheduler_job_kind", "kind"),
    )


class TaskReminder(TimestampMixin, Base):
    """Sent-reminder ledger: one row per task/kind/due-date delivery.

    The activity row is the notification the derived inbox already knows how
    to surface (actor NULL = system); ``activity_id`` links back for audit and
    is SET NULL if retention eventually sweeps the activity.
    """

    __tablename__ = "task_reminder"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("task.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    due_date: Mapped[date] = mapped_column(Date, nullable=False)
    activity_id: Mapped[int | None] = mapped_column(
        ForeignKey("activity_event.id", ondelete="SET NULL")
    )

    __table_args__ = (
        UniqueConstraint("task_id", "kind", "due_date", name="uq_task_reminder_triple"),
        CheckConstraint(enum_check("kind", REMINDER_KINDS), name="kind"),
        Index("ix_task_reminder_activity_id", "activity_id"),
    )
