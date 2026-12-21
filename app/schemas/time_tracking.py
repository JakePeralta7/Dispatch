"""Time tracking wire models: entries, timers, summaries and weekly timesheets."""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints

from app.models import TimeEntry
from app.vocabularies import TimesheetStatus

#: Longest free-text entry/timesheet note (chars, trimmed).
DescriptionText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]
#: A single entry cannot exceed 24 hours.
MAX_ENTRY_SECONDS = 86400


class TimeEntryCreate(BaseModel):
    """Manual time entry: a duration on a local work date."""

    work_date: date
    duration_seconds: Annotated[int, Field(ge=1, le=MAX_ENTRY_SECONDS)]
    description: DescriptionText | None = None
    billable: bool = True


class TimerStart(BaseModel):
    """Start the caller's timer; work_date defaults to today in their timezone."""

    work_date: date | None = None
    description: DescriptionText | None = None
    billable: bool = True


class TimerStop(BaseModel):
    """Stop a running timer; an optional version guards against races."""

    version: Annotated[int | None, Field(ge=1)] = None
    description: DescriptionText | None = None


class TimeEntryPatch(BaseModel):
    """Edit a completed entry (or a running timer's description/work_date).

    `version` is required (optimistic concurrency). Omitted fields are
    unchanged; an explicit null clears the nullable `description`.
    """

    description: DescriptionText | None = None
    work_date: date | None = None
    duration_seconds: Annotated[int | None, Field(ge=1, le=MAX_ENTRY_SECONDS)] = None
    billable: bool | None = None
    version: Annotated[int, Field(ge=1)]


class TimeEntryRead(BaseModel):
    id: int
    workspace_id: int
    project_id: int
    task_id: int
    task_key: str | None = None
    task_title: str | None = None
    user_id: int
    user_display_name: str | None = None
    work_date: date
    description: str | None
    billable: bool
    started_at: datetime | None
    ended_at: datetime | None
    duration_seconds: int | None
    is_running: bool
    version: int
    #: Whether the caller may edit/delete this entry (owner member+ or admin+).
    can_edit: bool = False
    created_at: datetime
    updated_at: datetime


class RunningTimerRead(BaseModel):
    """The caller's single active timer, or null when none is running."""

    entry: TimeEntryRead | None


class TaskTimeSummaryRead(BaseModel):
    """Task totals vs estimate: tracked seconds and the estimate in hours.

    The existing integer `estimate` is interpreted as hours for the
    `estimate_seconds` comparison (estimate * 3600). `total_seconds` is the
    aggregate completed time on the task; `my_*` fields are the caller's.
    """

    task_id: int
    total_seconds: int
    entry_count: int
    my_total_seconds: int
    my_entry_count: int
    running: bool
    estimate: int | None
    estimate_seconds: int | None


class TimesheetRead(BaseModel):
    """One user's weekly timesheet with its entries and permission flags."""

    workspace_id: int
    user_id: int
    user_display_name: str | None
    week_start: date
    week_end: date
    status: TimesheetStatus
    version: int
    submitted_at: datetime | None
    reviewed_by_id: int | None
    reviewed_by_display_name: str | None
    reviewed_at: datetime | None
    review_note: str | None
    total_seconds: int
    entry_count: int
    entries: list[TimeEntryRead]
    can_submit: bool
    can_withdraw: bool
    can_review: bool
    created_at: datetime | None
    updated_at: datetime | None


class TimesheetAction(BaseModel):
    """Submit/withdraw body; an existing row requires its version."""

    version: Annotated[int | None, Field(ge=1)] = None


class TimesheetReview(BaseModel):
    """Approve/reject body with optimistic version and optional note."""

    version: Annotated[int, Field(ge=1)]
    note: DescriptionText | None = None


class TimesheetSummaryRead(BaseModel):
    id: int
    workspace_id: int
    user_id: int
    user_display_name: str | None
    week_start: date
    week_end: date
    status: TimesheetStatus
    version: int
    total_seconds: int
    entry_count: int
    submitted_at: datetime | None
    reviewed_by_id: int | None
    reviewed_by_display_name: str | None
    reviewed_at: datetime | None
    review_note: str | None
    created_at: datetime
    updated_at: datetime


def time_entry_read(
    entry: TimeEntry,
    *,
    user_display_name: str | None = None,
    task_key: str | None = None,
    task_title: str | None = None,
    can_edit: bool = False,
) -> TimeEntryRead:
    return TimeEntryRead(
        id=entry.id,
        workspace_id=entry.workspace_id,
        project_id=entry.project_id,
        task_id=entry.task_id,
        task_key=task_key,
        task_title=task_title,
        user_id=entry.user_id,
        user_display_name=user_display_name,
        work_date=entry.work_date,
        description=entry.description,
        billable=bool(entry.billable),
        started_at=entry.started_at,
        ended_at=entry.ended_at,
        duration_seconds=entry.duration_seconds,
        is_running=entry.started_at is not None and entry.ended_at is None,
        version=entry.version,
        can_edit=can_edit,
        created_at=entry.created_at,
        updated_at=entry.updated_at,
    )
