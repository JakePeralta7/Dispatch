"""Time tracking resource: entries, timers, totals and weekly timesheets."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ..executor import OperationResult
from ..models import (
    TimeEntryCreate,
    TimeEntryPatch,
    TimerStart,
    TimerStop,
    TimesheetAction,
    TimesheetReview,
)

__all__ = ["TimeTrackingResource"]


class TimeTrackingResource:
    """Typed wrappers for the time entry, timer and timesheet operations."""

    operation_ids: tuple[str, ...] = (
        "time_entries.list",
        "time_entries.get",
        "time_entries.create",
        "time_entries.update",
        "time_entries.delete",
        "time_entries.stop",
        "time_entries.list_task",
        "time_entries.task_summary",
        "timers.start",
        "timers.current",
        "timers.stop",
        "timesheets.list",
        "timesheets.get",
        "timesheets.submit",
        "timesheets.withdraw",
        "timesheets.approve",
        "timesheets.reject",
    )

    def __init__(self, execute: Callable[..., OperationResult]) -> None:
        self._execute = execute

    def list_entries(self, **filters: Any) -> OperationResult:
        """List readable time entries (time_entries.list)."""
        return self._execute("time_entries.list", query=filters)

    def get_entry(self, entry_id: int) -> OperationResult:
        """Get one time entry (time_entries.get)."""
        return self._execute("time_entries.get", path_params={"entry_id": entry_id})

    def create_entry(self, task_id: int, body: TimeEntryCreate) -> OperationResult:
        """Log a manual entry on a task (time_entries.create)."""
        return self._execute("time_entries.create", path_params={"task_id": task_id}, body=body)

    def update_entry(self, entry_id: int, body: TimeEntryPatch) -> OperationResult:
        """Update an entry with its version (time_entries.update)."""
        return self._execute("time_entries.update", path_params={"entry_id": entry_id}, body=body)

    def delete_entry(self, entry_id: int, *, version: int | None = None) -> OperationResult:
        """Delete an entry, optionally version-guarded (time_entries.delete)."""
        query = {} if version is None else {"version": version}
        return self._execute("time_entries.delete", path_params={"entry_id": entry_id}, query=query)

    def stop_entry(self, entry_id: int, body: TimerStop | None = None) -> OperationResult:
        """Stop a specific running timer (time_entries.stop)."""
        return self._execute("time_entries.stop", path_params={"entry_id": entry_id}, body=body)

    def list_task_entries(self, task_id: int, **filters: Any) -> OperationResult:
        """List readable time entries for a task (time_entries.list_task)."""
        return self._execute(
            "time_entries.list_task", path_params={"task_id": task_id}, query=filters
        )

    def task_summary(self, task_id: int) -> OperationResult:
        """Task totals vs estimate (time_entries.task_summary)."""
        return self._execute("time_entries.task_summary", path_params={"task_id": task_id})

    def start_timer(self, task_id: int, body: TimerStart) -> OperationResult:
        """Start the caller's timer on a task (timers.start)."""
        return self._execute("timers.start", path_params={"task_id": task_id}, body=body)

    def current_timer(self) -> OperationResult:
        """The caller's running timer, if any (timers.current)."""
        return self._execute("timers.current")

    def stop_timer(self, body: TimerStop | None = None) -> OperationResult:
        """Stop the caller's running timer (timers.stop)."""
        return self._execute("timers.stop", body=body)

    def list_timesheets(self, workspace_id: int, **filters: Any) -> OperationResult:
        """List readable weekly timesheets (timesheets.list)."""
        return self._execute(
            "timesheets.list", path_params={"workspace_id": workspace_id}, query=filters
        )

    def get_timesheet(self, workspace_id: int, user_id: int, week_start: str) -> OperationResult:
        """Get one user's weekly timesheet (timesheets.get)."""
        return self._execute(
            "timesheets.get",
            path_params={
                "workspace_id": workspace_id,
                "user_id": user_id,
                "week_start": week_start,
            },
        )

    def submit_timesheet(
        self, workspace_id: int, user_id: int, week_start: str, body: TimesheetAction
    ) -> OperationResult:
        """Submit the caller's weekly timesheet (timesheets.submit)."""
        return self._execute(
            "timesheets.submit",
            path_params={
                "workspace_id": workspace_id,
                "user_id": user_id,
                "week_start": week_start,
            },
            body=body,
        )

    def withdraw_timesheet(
        self, workspace_id: int, user_id: int, week_start: str, body: TimesheetAction
    ) -> OperationResult:
        """Withdraw a submitted timesheet (timesheets.withdraw)."""
        return self._execute(
            "timesheets.withdraw",
            path_params={
                "workspace_id": workspace_id,
                "user_id": user_id,
                "week_start": week_start,
            },
            body=body,
        )

    def approve_timesheet(
        self, workspace_id: int, user_id: int, week_start: str, body: TimesheetReview
    ) -> OperationResult:
        """Approve a submitted timesheet (timesheets.approve)."""
        return self._execute(
            "timesheets.approve",
            path_params={
                "workspace_id": workspace_id,
                "user_id": user_id,
                "week_start": week_start,
            },
            body=body,
        )

    def reject_timesheet(
        self, workspace_id: int, user_id: int, week_start: str, body: TimesheetReview
    ) -> OperationResult:
        """Reject a submitted timesheet (timesheets.reject)."""
        return self._execute(
            "timesheets.reject",
            path_params={
                "workspace_id": workspace_id,
                "user_id": user_id,
                "week_start": week_start,
            },
            body=body,
        )
