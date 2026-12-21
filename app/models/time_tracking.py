"""Time tracking domain: time entries (manual and timer) and weekly timesheets.

A time entry belongs to one user and one task (project/workspace denormalised
for scoped queries). Manual entries carry a duration with no timestamps; timer
entries carry ``started_at`` and are running while ``ended_at`` is NULL, with
at most one running timer per user (partial unique index).

A timesheet is the weekly approval record for one user in one workspace,
keyed by the Monday ``week_start`` of the entry ``work_date`` dates. A missing
row is the API's implicit ``draft`` state; once submitted the row carries
``submitted``/``approved``/``rejected`` and both ``submitted`` and ``approved``
lock the week's entries against writes.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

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
    true,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.base import TimestampMixin, enum_check
from app.vocabularies import TIMESHEET_STATUSES

#: A single entry cannot exceed 24 hours (86,400 seconds).
MAX_ENTRY_SECONDS = 86400
#: Most entries one user may have in a single workspace week.
MAX_WEEK_ENTRIES = 500


class TimeEntry(TimestampMixin, Base):
    """One tracked-time record for a user on a task.

    State invariant (database CHECK): either a manual completed entry
    (``started_at``/``ended_at`` NULL, ``duration_seconds`` set), a running timer
    (``started_at`` set, ``ended_at`` and ``duration_seconds`` NULL) or a stopped
    timer (both timestamps and ``duration_seconds`` set). ``version`` is the
    optimistic-concurrency counter shared by updates and timer stop.
    """

    __tablename__ = "time_entry"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[int] = mapped_column(
        ForeignKey("project.id", ondelete="CASCADE"), nullable=False
    )
    task_id: Mapped[int] = mapped_column(ForeignKey("task.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("user.id", ondelete="CASCADE"), nullable=False)
    #: Local calendar date the entry is attributed to (timesheet week key).
    work_date: Mapped[date] = mapped_column(Date, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    #: Whether this entry is billable work (rates/currency are deferred).
    billable: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_seconds: Mapped[int | None] = mapped_column(Integer)
    version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )

    __table_args__ = (
        CheckConstraint(
            "duration_seconds IS NULL OR (duration_seconds >= 1 AND duration_seconds <= 86400)",
            name="duration_range",
        ),
        CheckConstraint(
            "(started_at IS NULL AND ended_at IS NULL AND duration_seconds IS NOT NULL) OR "
            "(started_at IS NOT NULL AND ("
            "(ended_at IS NULL AND duration_seconds IS NULL) OR "
            "(ended_at IS NOT NULL AND duration_seconds IS NOT NULL AND ended_at > started_at)"
            "))",
            name="state",
        ),
        CheckConstraint("version >= 1", name="version_positive"),
        Index("ix_time_entry_task_id", "task_id"),
        Index("ix_time_entry_project_work_date", "project_id", "work_date"),
        Index("ix_time_entry_user_work_date", "user_id", "work_date"),
        Index("ix_time_entry_workspace_user_work_date", "workspace_id", "user_id", "work_date"),
        Index(
            "uq_time_entry_running_user",
            "user_id",
            unique=True,
            postgresql_where=text("started_at IS NOT NULL AND ended_at IS NULL"),
        ),
    )


class Timesheet(TimestampMixin, Base):
    """Weekly approval state for one user's work in one workspace.

    ``week_start`` is the Monday of the work_date week (database CHECK).
    A missing row is an implicit draft; the row is created on first submit.
    """

    __tablename__ = "timesheet"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[int] = mapped_column(ForeignKey("user.id", ondelete="CASCADE"), nullable=False)
    week_start: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="draft", server_default="draft"
    )
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reviewed_by_id: Mapped[int | None] = mapped_column(ForeignKey("user.id", ondelete="SET NULL"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    review_note: Mapped[str | None] = mapped_column(Text)
    version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )

    __table_args__ = (
        UniqueConstraint("user_id", "workspace_id", "week_start", name="uq_timesheet_user_week"),
        CheckConstraint(enum_check("status", TIMESHEET_STATUSES), name="status"),
        CheckConstraint("EXTRACT(ISODOW FROM week_start) = 1", name="week_start_monday"),
        CheckConstraint("version >= 1", name="version_positive"),
        Index("ix_timesheet_workspace_week", "workspace_id", "week_start"),
        Index("ix_timesheet_workspace_status", "workspace_id", "status"),
    )


def monday_of(day: date) -> date:
    """The Monday of the ISO week containing *day*."""
    return day - timedelta(days=day.weekday())
