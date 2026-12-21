"""Time tracking tools: entries, timers, task totals and weekly timesheets.

Reads are always available; writes register only when not read-only. Entries
are private to their owner (project admin+ can inspect within visible
projects), and the timesheet tools expose the submit/withdraw/approve/reject
workflow with the server's optimistic versions. CSV exports are returned
verbatim (untrusted=False) like other exports.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import Field

from dispatch_mcp import idempotency, runtime, safety
from dispatch_mcp.client import DispatchClient
from dispatch_mcp.helpers._shared import (
    check_updated_at,
    deleted,
    destructive_gate,
    one,
    paged_offset,
    require_mutable,
    write,
)
from dispatch_mcp.results import DeletedResult, ListResult
from dispatch_mcp.schema import (
    Confirm,
    DateString,
    DestructiveDryRun,
    Detail,
    DurationSeconds,
    ExpectedUpdatedAt,
    IdempotencyKey,
    Limit,
    Page,
    PlanToken,
    ProjectId,
    TaskId,
    TimeEntryId,
    TimeEntryVersion,
    UserId,
    WeekStart,
    WorkspaceId,
)

TimesheetStatus = Literal["draft", "submitted", "approved", "rejected"]
TimeEntryDescription = Annotated[
    str | None,
    Field(description="Optional free-text description (max 2000 chars).", max_length=2000),
]
TimesheetNote = Annotated[
    str | None,
    Field(description="Optional reviewer note (max 2000 chars).", max_length=2000),
]


def _query(params: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in params.items() if value is not None}


# --- reads ----------------------------------------------------------------------


@runtime.dispatch_errors
def do_list_time_entries(
    client: DispatchClient,
    *,
    task_id: int | None = None,
    project_id: int | None = None,
    user_id: int | None = None,
    from_date: str | None = None,
    to_date: str | None = None,
    running: bool | None = None,
    billable: bool | None = None,
    page: int = 1,
    limit: int = 50,
) -> ListResult:
    return paged_offset(
        client,
        "GET",
        "/time-entries",
        params=_query(
            {
                "task_id": task_id,
                "project_id": project_id,
                "user_id": user_id,
                "from_date": from_date,
                "to_date": to_date,
                "running": running,
                "billable": billable,
            }
        ),
        page=page,
        limit=limit,
    )


@runtime.dispatch_errors
def do_get_time_entry(client: DispatchClient, entry_id: int) -> dict[str, Any]:
    return one(client, "GET", f"/time-entries/{entry_id}")


@runtime.dispatch_errors
def do_get_task_time_summary(client: DispatchClient, task_id: int) -> dict[str, Any]:
    return one(client, "GET", f"/tasks/{task_id}/time-summary")


@runtime.dispatch_errors
def do_get_running_timer(client: DispatchClient) -> dict[str, Any]:
    return one(client, "GET", "/timer")


@runtime.dispatch_errors
def do_list_timesheets(
    client: DispatchClient,
    workspace_id: int,
    *,
    user_id: int | None = None,
    status: str | None = None,
    from_week: str | None = None,
    to_week: str | None = None,
    page: int = 1,
    limit: int = 50,
) -> ListResult:
    return paged_offset(
        client,
        "GET",
        f"/workspaces/{workspace_id}/timesheets",
        params=_query(
            {
                "user_id": user_id,
                "status": status,
                "from_week": from_week,
                "to_week": to_week,
            }
        ),
        page=page,
        limit=limit,
    )


@runtime.dispatch_errors
def do_get_timesheet(
    client: DispatchClient, workspace_id: int, user_id: int, week_start: str
) -> dict[str, Any]:
    return one(client, "GET", f"/workspaces/{workspace_id}/timesheets/{user_id}/{week_start}")


@runtime.dispatch_errors
def do_export_timesheet_csv(
    client: DispatchClient, workspace_id: int, user_id: int, week_start: str
) -> dict[str, Any]:
    response = client.request_response(
        "GET",
        f"/workspaces/{workspace_id}/timesheets/{user_id}/{week_start}/export",
        params={"format": "csv"},
    )
    return {"workspace_id": workspace_id, "user_id": user_id, "format": "csv", "csv": response.text}


@runtime.dispatch_errors
def do_export_project_time_csv(
    client: DispatchClient,
    project_id: int,
    *,
    from_date: str | None = None,
    to_date: str | None = None,
    user_id: int | None = None,
) -> dict[str, Any]:
    response = client.request_response(
        "GET",
        f"/projects/{project_id}/time-entries/export",
        params=_query(
            {"format": "csv", "from_date": from_date, "to_date": to_date, "user_id": user_id}
        ),
    )
    return {"project_id": project_id, "format": "csv", "csv": response.text}


@runtime.tool(annotations=runtime.READ_ONLY)
def list_time_entries(
    task_id: TaskId | None = None,
    project_id: ProjectId | None = None,
    user_id: UserId | None = None,
    from_date: DateString | None = None,
    to_date: DateString | None = None,
    running: bool | None = None,
    billable: bool | None = None,
    page: Page = 1,
    limit: Limit = 50,
    detail: Detail = "detailed",
) -> ListResult:
    """List readable time entries (own, or admin-visible project entries)."""
    return do_list_time_entries(
        runtime.get_client(),
        task_id=task_id,
        project_id=project_id,
        user_id=user_id,
        from_date=from_date,
        to_date=to_date,
        running=running,
        billable=billable,
        page=page,
        limit=limit,
    )


@runtime.tool(annotations=runtime.READ_ONLY)
def get_time_entry(entry_id: TimeEntryId, detail: Detail = "detailed") -> dict[str, Any]:
    """Get one readable time entry (others' private entries are NOT_FOUND)."""
    return do_get_time_entry(runtime.get_client(), entry_id)


@runtime.tool(annotations=runtime.READ_ONLY)
def get_task_time_summary(task_id: TaskId, detail: Detail = "detailed") -> dict[str, Any]:
    """Tracked time total vs estimate for one task (estimate in hours)."""
    return do_get_task_time_summary(runtime.get_client(), task_id)


@runtime.tool(annotations=runtime.READ_ONLY)
def get_running_timer(detail: Detail = "detailed") -> dict[str, Any]:
    """Get the caller's running timer, or entry=null when none is running."""
    return do_get_running_timer(runtime.get_client())


@runtime.tool(annotations=runtime.READ_ONLY)
def list_timesheets(
    workspace_id: WorkspaceId,
    user_id: UserId | None = None,
    status: TimesheetStatus | None = None,
    from_week: WeekStart | None = None,
    to_week: WeekStart | None = None,
    page: Page = 1,
    limit: Limit = 50,
    detail: Detail = "detailed",
) -> ListResult:
    """List persisted weekly timesheets (workspace admin+ all, members own)."""
    return do_list_timesheets(
        runtime.get_client(),
        workspace_id,
        user_id=user_id,
        status=status,
        from_week=from_week,
        to_week=to_week,
        page=page,
        limit=limit,
    )


@runtime.tool(annotations=runtime.READ_ONLY)
def get_timesheet(
    workspace_id: WorkspaceId,
    user_id: UserId,
    week_start: WeekStart,
    detail: Detail = "detailed",
) -> dict[str, Any]:
    """Get one user's weekly timesheet with entries and permission flags."""
    return do_get_timesheet(runtime.get_client(), workspace_id, user_id, week_start)


# untrusted=False: verbatim data exports must round-trip; CSV is still untrusted.
@runtime.tool(annotations=runtime.READ_ONLY, untrusted=False)
def export_timesheet_csv(
    workspace_id: WorkspaceId, user_id: UserId, week_start: WeekStart
) -> dict[str, Any]:
    """Export one weekly timesheet as CSV text (verbatim, untrusted content)."""
    return do_export_timesheet_csv(runtime.get_client(), workspace_id, user_id, week_start)


@runtime.tool(annotations=runtime.READ_ONLY, untrusted=False)
def export_project_time_csv(
    project_id: ProjectId,
    from_date: DateString | None = None,
    to_date: DateString | None = None,
    user_id: UserId | None = None,
) -> dict[str, Any]:
    """Export readable project time entries as CSV text (verbatim, untrusted)."""
    return do_export_project_time_csv(
        runtime.get_client(),
        project_id,
        from_date=from_date,
        to_date=to_date,
        user_id=user_id,
    )


# --- writes ---------------------------------------------------------------------


@runtime.dispatch_errors
def do_create_time_entry(
    client: DispatchClient,
    task_id: int,
    work_date: str,
    duration_seconds: int,
    description: str | None = None,
    billable: bool = True,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    def call() -> dict[str, Any]:
        body: dict[str, Any] = {
            "work_date": work_date,
            "duration_seconds": duration_seconds,
            "billable": billable,
        }
        if description is not None:
            body["description"] = description
        return write(client, "POST", f"/tasks/{task_id}/time-entries", json=body)

    return idempotency.run(
        "create_time_entry",
        idempotency_key,
        {
            "task_id": task_id,
            "work_date": work_date,
            "duration_seconds": duration_seconds,
            "description": description,
            "billable": billable,
        },
        call,
    )


@runtime.dispatch_errors
def do_start_timer(
    client: DispatchClient,
    task_id: int,
    work_date: str | None = None,
    description: str | None = None,
    billable: bool = True,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    def call() -> dict[str, Any]:
        body: dict[str, Any] = {"billable": billable}
        if work_date is not None:
            body["work_date"] = work_date
        if description is not None:
            body["description"] = description
        return write(client, "POST", f"/tasks/{task_id}/timer/start", json=body)

    return idempotency.run(
        "start_timer",
        idempotency_key,
        {
            "task_id": task_id,
            "work_date": work_date,
            "description": description,
            "billable": billable,
        },
        call,
    )


@runtime.dispatch_errors
def do_stop_timer(
    client: DispatchClient,
    version: int | None = None,
    description: str | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {}
    if version is not None:
        body["version"] = version
    if description is not None:
        body["description"] = description
    return write(client, "POST", "/timer/stop", json=body)


@runtime.dispatch_errors
def do_stop_time_entry(
    client: DispatchClient,
    entry_id: int,
    version: int | None = None,
    description: str | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {}
    if version is not None:
        body["version"] = version
    if description is not None:
        body["description"] = description
    return write(client, "POST", f"/time-entries/{entry_id}/stop", json=body)


@runtime.dispatch_errors
def do_update_time_entry(
    client: DispatchClient,
    entry_id: int,
    version: int,
    description: str | None = None,
    work_date: str | None = None,
    duration_seconds: int | None = None,
    billable: bool | None = None,
    clear_description: bool = False,
    expected_updated_at: str | None = None,
) -> dict[str, Any]:
    require_mutable(
        "update_time_entry",
        description=description,
        work_date=work_date,
        duration_seconds=duration_seconds,
        billable=billable,
        clear_description=clear_description if clear_description else None,
    )
    if clear_description and description is not None:
        raise runtime.DispatchMcpError(
            "INVALID_INPUT",
            "update_time_entry: pass either description or clear_description=true, not both",
        )
    if expected_updated_at is not None:
        check_updated_at(
            one(client, "GET", f"/time-entries/{entry_id}"),
            expected_updated_at,
            "time entry",
        )
    body: dict[str, Any] = {"version": version}
    if clear_description:
        body["description"] = None
    elif description is not None:
        body["description"] = description
    if work_date is not None:
        body["work_date"] = work_date
    if duration_seconds is not None:
        body["duration_seconds"] = duration_seconds
    if billable is not None:
        body["billable"] = billable
    return write(client, "PATCH", f"/time-entries/{entry_id}", json=body)


def _delete_time_entry_plan(client: DispatchClient, entry_id: int) -> safety.Plan:
    saved = one(client, "GET", f"/time-entries/{entry_id}")
    target = {
        key: saved[key]
        for key in (
            "id",
            "task_id",
            "user_id",
            "work_date",
            "duration_seconds",
            "version",
            "updated_at",
        )
        if saved.get(key) is not None
    }
    return safety.Plan(
        tool="delete_time_entry",
        action="delete time entry",
        arguments={"entry_id": entry_id},
        target=target,
    )


@runtime.dispatch_errors
def do_delete_time_entry(
    client: DispatchClient,
    entry_id: int,
    *,
    version: int | None = None,
    confirm: bool = False,
    dry_run: bool = False,
    plan_token: str | None = None,
) -> DeletedResult:
    gate = destructive_gate(
        "delete_time_entry",
        confirm=confirm,
        dry_run=dry_run,
        plan_token=plan_token,
        plan=lambda: _delete_time_entry_plan(client, entry_id),
    )
    if gate is not None:
        return gate
    params = {} if version is None else {"version": version}
    return deleted(client, "DELETE", f"/time-entries/{entry_id}", params=params)


@runtime.dispatch_errors
def do_submit_timesheet(
    client: DispatchClient,
    workspace_id: int,
    user_id: int,
    week_start: str,
    version: int | None = None,
) -> dict[str, Any]:
    body = {} if version is None else {"version": version}
    return write(
        client,
        "POST",
        f"/workspaces/{workspace_id}/timesheets/{user_id}/{week_start}/submit",
        json=body,
    )


@runtime.dispatch_errors
def do_withdraw_timesheet(
    client: DispatchClient,
    workspace_id: int,
    user_id: int,
    week_start: str,
    version: int,
) -> dict[str, Any]:
    return write(
        client,
        "POST",
        f"/workspaces/{workspace_id}/timesheets/{user_id}/{week_start}/withdraw",
        json={"version": version},
    )


@runtime.dispatch_errors
def do_approve_timesheet(
    client: DispatchClient,
    workspace_id: int,
    user_id: int,
    week_start: str,
    version: int,
    note: str | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {"version": version}
    if note is not None:
        body["note"] = note
    return write(
        client,
        "POST",
        f"/workspaces/{workspace_id}/timesheets/{user_id}/{week_start}/approve",
        json=body,
    )


@runtime.dispatch_errors
def do_reject_timesheet(
    client: DispatchClient,
    workspace_id: int,
    user_id: int,
    week_start: str,
    version: int,
    note: str | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {"version": version}
    if note is not None:
        body["note"] = note
    return write(
        client,
        "POST",
        f"/workspaces/{workspace_id}/timesheets/{user_id}/{week_start}/reject",
        json=body,
    )


# --- write registration ---------------------------------------------------------


def _register_create_time_entry() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def create_time_entry(
        task_id: TaskId,
        work_date: DateString,
        duration_seconds: DurationSeconds,
        description: TimeEntryDescription = None,
        billable: bool = True,
        idempotency_key: IdempotencyKey = None,
    ) -> dict[str, Any]:
        """Log a manual time entry on a task (member+; max 24h; billable flag)."""
        return do_create_time_entry(
            runtime.get_client(),
            task_id,
            work_date,
            duration_seconds,
            description,
            billable,
            idempotency_key,
        )


def _register_start_timer() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def start_timer(
        task_id: TaskId,
        work_date: DateString | None = None,
        description: TimeEntryDescription = None,
        billable: bool = True,
        idempotency_key: IdempotencyKey = None,
    ) -> dict[str, Any]:
        """Start the caller's timer on a task (one running timer per user)."""
        return do_start_timer(
            runtime.get_client(),
            task_id,
            work_date,
            description,
            billable,
            idempotency_key,
        )


def _register_stop_timer() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def stop_timer(
        version: TimeEntryVersion | None = None,
        description: TimeEntryDescription = None,
    ) -> dict[str, Any]:
        """Stop the caller's running timer and compute its duration."""
        return do_stop_timer(runtime.get_client(), version, description)


def _register_stop_time_entry() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def stop_time_entry(
        entry_id: TimeEntryId,
        version: TimeEntryVersion | None = None,
        description: TimeEntryDescription = None,
    ) -> dict[str, Any]:
        """Stop a specific running entry (owner member+ or project admin+)."""
        return do_stop_time_entry(runtime.get_client(), entry_id, version, description)


def _register_update_time_entry() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def update_time_entry(
        entry_id: TimeEntryId,
        version: TimeEntryVersion,
        description: TimeEntryDescription = None,
        work_date: DateString | None = None,
        duration_seconds: DurationSeconds | None = None,
        billable: bool | None = None,
        clear_description: bool = False,
        expected_updated_at: ExpectedUpdatedAt = None,
    ) -> dict[str, Any]:
        """Update a time entry (>=1 field); version required; clear_description clears it."""
        return do_update_time_entry(
            runtime.get_client(),
            entry_id,
            version,
            description,
            work_date,
            duration_seconds,
            billable,
            clear_description,
            expected_updated_at,
        )


def _register_delete_time_entry() -> None:
    @runtime.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def delete_time_entry(
        entry_id: TimeEntryId,
        version: TimeEntryVersion | None = None,
        confirm: Confirm = False,
        dry_run: DestructiveDryRun = False,
        plan_token: PlanToken = None,
    ) -> DeletedResult:
        """Delete a time entry; dry_run previews, confirm=true applies."""
        return do_delete_time_entry(
            runtime.get_client(),
            entry_id,
            version=version,
            confirm=confirm,
            dry_run=dry_run,
            plan_token=plan_token,
        )


def _register_submit_timesheet() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def submit_timesheet(
        workspace_id: WorkspaceId,
        user_id: UserId,
        week_start: WeekStart,
        version: TimeEntryVersion | None = None,
    ) -> dict[str, Any]:
        """Submit the caller's weekly timesheet (locks the week)."""
        return do_submit_timesheet(runtime.get_client(), workspace_id, user_id, week_start, version)


def _register_withdraw_timesheet() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def withdraw_timesheet(
        workspace_id: WorkspaceId,
        user_id: UserId,
        week_start: WeekStart,
        version: TimeEntryVersion,
    ) -> dict[str, Any]:
        """Withdraw a submitted timesheet back to draft."""
        return do_withdraw_timesheet(
            runtime.get_client(), workspace_id, user_id, week_start, version
        )


def _register_approve_timesheet() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def approve_timesheet(
        workspace_id: WorkspaceId,
        user_id: UserId,
        week_start: WeekStart,
        version: TimeEntryVersion,
        note: TimesheetNote = None,
    ) -> dict[str, Any]:
        """Approve a submitted timesheet (workspace admin+, never own)."""
        return do_approve_timesheet(
            runtime.get_client(), workspace_id, user_id, week_start, version, note
        )


def _register_reject_timesheet() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def reject_timesheet(
        workspace_id: WorkspaceId,
        user_id: UserId,
        week_start: WeekStart,
        version: TimeEntryVersion,
        note: TimesheetNote = None,
    ) -> dict[str, Any]:
        """Reject a submitted timesheet (workspace admin+, never own)."""
        return do_reject_timesheet(
            runtime.get_client(), workspace_id, user_id, week_start, version, note
        )


_WRITE_REGISTRARS = (
    _register_create_time_entry,
    _register_start_timer,
    _register_stop_timer,
    _register_stop_time_entry,
    _register_update_time_entry,
    _register_delete_time_entry,
    _register_submit_timesheet,
    _register_withdraw_timesheet,
    _register_approve_timesheet,
    _register_reject_timesheet,
)


def register_writes() -> None:
    """Register this domain's write tools."""
    for register in _WRITE_REGISTRARS:
        register()


__all__ = [
    "do_approve_timesheet",
    "do_create_time_entry",
    "do_delete_time_entry",
    "do_export_project_time_csv",
    "do_export_timesheet_csv",
    "do_get_running_timer",
    "do_get_task_time_summary",
    "do_get_time_entry",
    "do_get_timesheet",
    "do_list_time_entries",
    "do_list_timesheets",
    "do_reject_timesheet",
    "do_start_timer",
    "do_stop_time_entry",
    "do_stop_timer",
    "do_submit_timesheet",
    "do_update_time_entry",
    "do_withdraw_timesheet",
    "export_project_time_csv",
    "export_timesheet_csv",
    "get_running_timer",
    "get_task_time_summary",
    "get_time_entry",
    "get_timesheet",
    "list_time_entries",
    "list_timesheets",
    "register_writes",
]
