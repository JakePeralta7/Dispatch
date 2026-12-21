"""Time tracking HTTP routes: entries, timers, task totals and timesheets.

Authorization, validation, locking and CSV rendering live in
app.services.time_tracking; these handlers only adapt parameters and shape
responses.
"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Query, Response

from app.api.deps import Caller, DbSession
from app.schemas.common import Items
from app.schemas.time_tracking import (
    RunningTimerRead,
    TaskTimeSummaryRead,
    TimeEntryCreate,
    TimeEntryPatch,
    TimeEntryRead,
    TimerStart,
    TimerStop,
    TimesheetAction,
    TimesheetRead,
    TimesheetReview,
    TimesheetSummaryRead,
)
from app.services import time_tracking as time_service
from app.vocabularies import TimesheetStatus

router = APIRouter(tags=["time"])


def _csv_response(body: str, filename: str) -> Response:
    return Response(
        content="\ufeff" + body,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _require_csv(format: str) -> None:
    if format != "csv":
        raise time_service._invalid("format", "Use format=csv.")


@router.get("/time-entries", response_model=Items[TimeEntryRead])
async def list_time_entries(
    db: DbSession,
    current: Caller,
    task_id: int | None = Query(default=None, ge=1),
    project_id: int | None = Query(default=None, ge=1),
    user_id: int | None = Query(default=None, ge=1),
    from_date: date | None = None,
    to_date: date | None = None,
    running: bool | None = None,
    billable: bool | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> Items[TimeEntryRead]:
    """List readable time entries (own, or all in projects where admin+)."""
    return await time_service.list_entries(
        db,
        current.user,
        task_id=task_id,
        project_id=project_id,
        user_id=user_id,
        date_from=from_date,
        date_to=to_date,
        running=running,
        billable=billable,
        limit=limit,
        offset=offset,
    )


@router.get("/time-entries/{entry_id}", response_model=TimeEntryRead)
async def get_time_entry(entry_id: int, db: DbSession, current: Caller) -> TimeEntryRead:
    """One readable time entry (others' private entries are 404)."""
    return await time_service.get_entry(db, current.user, entry_id)


@router.patch("/time-entries/{entry_id}", response_model=TimeEntryRead)
async def update_time_entry(
    entry_id: int, payload: TimeEntryPatch, db: DbSession, current: Caller
) -> TimeEntryRead:
    """Edit an entry (member+ owner or project admin+); version is required."""
    return await time_service.update_entry(db, current.user, entry_id, payload)


@router.delete("/time-entries/{entry_id}", status_code=204)
async def delete_time_entry(
    entry_id: int,
    db: DbSession,
    current: Caller,
    version: int | None = Query(default=None, ge=1),
) -> Response:
    """Delete an entry (member+ owner or project admin+); locked weeks 409."""
    await time_service.delete_entry(db, current.user, entry_id, version=version)
    return Response(status_code=204)


@router.post("/tasks/{task_id}/time-entries", response_model=TimeEntryRead, status_code=201)
async def create_time_entry(
    task_id: int, payload: TimeEntryCreate, db: DbSession, current: Caller
) -> TimeEntryRead:
    """Log a manual time entry on a task (member+)."""
    return await time_service.create_entry(db, current.user, task_id, payload)


@router.get("/tasks/{task_id}/time-entries", response_model=Items[TimeEntryRead])
async def list_task_time_entries(
    task_id: int,
    db: DbSession,
    current: Caller,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> Items[TimeEntryRead]:
    """Readable time entries for one task (viewer+; own unless admin+)."""
    return await time_service.list_task_entries(
        db, current.user, task_id, limit=limit, offset=offset
    )


@router.get("/tasks/{task_id}/time-summary", response_model=TaskTimeSummaryRead)
async def task_time_summary(task_id: int, db: DbSession, current: Caller) -> TaskTimeSummaryRead:
    """Task tracked totals vs its estimate (viewer+ aggregate)."""
    return await time_service.task_time_summary(db, current.user, task_id)


@router.post("/tasks/{task_id}/timer/start", response_model=TimeEntryRead, status_code=201)
async def start_timer(
    task_id: int, payload: TimerStart, db: DbSession, current: Caller
) -> TimeEntryRead:
    """Start the caller's timer on a task (member+; one running timer per user)."""
    return await time_service.start_timer(db, current.user, task_id, payload)


@router.get("/timer", response_model=RunningTimerRead)
async def get_running_timer(db: DbSession, current: Caller) -> RunningTimerRead:
    """Return the caller's current running timer, if any."""
    return await time_service.get_running_timer(db, current.user)


@router.post("/timer/stop", response_model=TimeEntryRead)
async def stop_timer(
    db: DbSession,
    current: Caller,
    payload: TimerStop | None = None,
) -> TimeEntryRead:
    """Stop the caller's running timer (duration derived from server time)."""
    return await time_service.stop_timer(db, current.user, payload)


@router.post("/time-entries/{entry_id}/stop", response_model=TimeEntryRead)
async def stop_time_entry(
    entry_id: int,
    db: DbSession,
    current: Caller,
    payload: TimerStop | None = None,
) -> TimeEntryRead:
    """Stop a specific running entry (owner member+ or project admin+)."""
    return await time_service.stop_entry(db, current.user, entry_id, payload)


@router.get("/projects/{project_id}/time-entries/export")
async def export_project_time_entries(
    project_id: int,
    db: DbSession,
    current: Caller,
    format: str = Query(default="csv"),
    from_date: date | None = None,
    to_date: date | None = None,
    user_id: int | None = Query(default=None, ge=1),
) -> Response:
    """Export readable project time entries as CSV (formula-neutralised)."""
    _require_csv(format)
    filename, body = await time_service.project_time_csv(
        db,
        current.user,
        project_id,
        date_from=from_date,
        date_to=to_date,
        user_id=user_id,
    )
    return _csv_response(body, filename)


@router.get("/workspaces/{workspace_id}/timesheets", response_model=Items[TimesheetSummaryRead])
async def list_timesheets(
    workspace_id: int,
    db: DbSession,
    current: Caller,
    user_id: int | None = Query(default=None, ge=1),
    status: TimesheetStatus | None = None,
    from_week: date | None = None,
    to_week: date | None = None,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> Items[TimesheetSummaryRead]:
    """List submitted/reviewed timesheets (workspace admin+ all, members own)."""
    return await time_service.list_timesheets(
        db,
        current.user,
        workspace_id,
        user_id=user_id,
        status=status,
        from_week=from_week,
        to_week=to_week,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/workspaces/{workspace_id}/timesheets/{user_id}/{week_start}",
    response_model=TimesheetRead,
)
async def get_timesheet(
    workspace_id: int,
    user_id: int,
    week_start: date,
    db: DbSession,
    current: Caller,
) -> TimesheetRead:
    """One user's weekly timesheet with entries and permission flags."""
    return await time_service.get_timesheet(db, current.user, workspace_id, user_id, week_start)


@router.post(
    "/workspaces/{workspace_id}/timesheets/{user_id}/{week_start}/submit",
    response_model=TimesheetRead,
)
async def submit_timesheet(
    workspace_id: int,
    user_id: int,
    week_start: date,
    payload: TimesheetAction,
    db: DbSession,
    current: Caller,
) -> TimesheetRead:
    """Submit the caller's weekly timesheet (locks the week)."""
    return await time_service.submit_timesheet(
        db, current.user, workspace_id, user_id, week_start, payload
    )


@router.post(
    "/workspaces/{workspace_id}/timesheets/{user_id}/{week_start}/withdraw",
    response_model=TimesheetRead,
)
async def withdraw_timesheet(
    workspace_id: int,
    user_id: int,
    week_start: date,
    payload: TimesheetAction,
    db: DbSession,
    current: Caller,
) -> TimesheetRead:
    """Withdraw the caller's submitted timesheet back to draft."""
    return await time_service.withdraw_timesheet(
        db, current.user, workspace_id, user_id, week_start, payload
    )


@router.post(
    "/workspaces/{workspace_id}/timesheets/{user_id}/{week_start}/approve",
    response_model=TimesheetRead,
)
async def approve_timesheet(
    workspace_id: int,
    user_id: int,
    week_start: date,
    payload: TimesheetReview,
    db: DbSession,
    current: Caller,
) -> TimesheetRead:
    """Approve a submitted timesheet (workspace admin+, never own)."""
    return await time_service.approve_timesheet(
        db, current.user, workspace_id, user_id, week_start, payload
    )


@router.post(
    "/workspaces/{workspace_id}/timesheets/{user_id}/{week_start}/reject",
    response_model=TimesheetRead,
)
async def reject_timesheet(
    workspace_id: int,
    user_id: int,
    week_start: date,
    payload: TimesheetReview,
    db: DbSession,
    current: Caller,
) -> TimesheetRead:
    """Reject a submitted timesheet (workspace admin+, never own)."""
    return await time_service.reject_timesheet(
        db, current.user, workspace_id, user_id, week_start, payload
    )


@router.get("/workspaces/{workspace_id}/timesheets/{user_id}/{week_start}/export")
async def export_timesheet(
    workspace_id: int,
    user_id: int,
    week_start: date,
    db: DbSession,
    current: Caller,
    format: str = Query(default="csv"),
) -> Response:
    """Export one weekly timesheet as CSV (owner or workspace admin+)."""
    _require_csv(format)
    filename, body = await time_service.timesheet_csv(
        db, current.user, workspace_id, user_id, week_start
    )
    return _csv_response(body, filename)
