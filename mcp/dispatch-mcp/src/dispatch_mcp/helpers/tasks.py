"""Task read tools (list/get/by-key/activity), tags and attachment lists."""

from __future__ import annotations

from typing import Annotated, Any, Literal
from urllib.parse import quote

from pydantic import Field

from dispatch_mcp import idempotency, runtime, safety
from dispatch_mcp.client import DispatchClient
from dispatch_mcp.helpers._shared import (
    check_updated_at,
    deleted,
    destructive_gate,
    one,
    paged_all,
    paged_cursor,
    paged_offset,
    require_mutable,
    success,
    write,
)
from dispatch_mcp.operations import Operations
from dispatch_mcp.results import DeletedResult, ListResult, SuccessResult, object_value
from dispatch_mcp.schema import (
    AssigneeIds,
    AttachmentId,
    BoardId,
    Confirm,
    CustomFieldId,
    DestructiveDryRun,
    Detail,
    ExpectedUpdatedAt,
    IdempotencyKey,
    Limit,
    Page,
    PlanToken,
    ProjectId,
    RelationId,
    StatusId,
    TagId,
    TaskId,
    TaskKey,
    UserId,
    WorkspaceId,
)

StatusCategory = Literal["todo", "in_progress", "done"]
DueFilter = Literal["overdue", "today", "week", "none"]
TaskPriority = Literal["none", "low", "medium", "high", "urgent"]
RelationKind = Literal["blocks", "related"]
ApprovalPolicy = Literal["any", "all"]
ApprovalDecisionKind = Literal["approved", "changes_requested", "rejected"]
ApprovalListState = Literal[
    "pending", "approved", "changes_requested", "rejected", "cancelled", "all"
]
ApproverIds = Annotated[
    list[UserId],
    Field(
        min_length=1,
        max_length=50,
        description="Project member user ids who must sign off.",
    ),
]
ApprovalVersion = Annotated[
    int,
    Field(ge=1, description="The task's current version; a stale value is a conflict."),
]
ApprovalNote = Annotated[
    str | None,
    Field(max_length=2000, description="Optional note recorded with the action."),
]
TaskSort = Literal[
    "status:asc",
    "status:desc",
    "position:asc",
    "position:desc",
    "priority:asc",
    "priority:desc",
    "due_date:asc",
    "due_date:desc",
    "start_date:asc",
    "start_date:desc",
    "created_at:asc",
    "created_at:desc",
    "updated_at:asc",
    "updated_at:desc",
    "title:asc",
    "title:desc",
    "key:asc",
    "key:desc",
    "assignee:asc",
    "assignee:desc",
]
RecurrenceFrequency = Literal["daily", "weekly", "monthly", "yearly"]
RruleText = Annotated[
    str,
    Field(
        description=(
            "RRULE subset: FREQ=DAILY|WEEKLY|MONTHLY|YEARLY with optional "
            "INTERVAL, BYDAY, BYMONTHDAY and UNTIL."
        ),
        max_length=500,
    ),
]
AfterId = Annotated[
    int,
    Field(
        description="Activity cursor: return only entries with an id greater than this.",
        ge=0,
    ),
]
CustomFieldValues = Annotated[
    dict[str, Any] | None,
    Field(
        description=(
            'Custom field values keyed by field id (for example {"12": "Critical"}); '
            "a null value clears the field."
        )
    ),
]
MilestoneFlag = Annotated[
    bool | None,
    Field(description="Milestone flag; true requires a due date."),
]
MilestoneFilter = Annotated[
    bool | None,
    Field(description="Filter by milestone flag (true = only milestones)."),
]
AcknowledgeBlockers = Annotated[
    bool,
    Field(
        description=(
            "Resend after a 409 task_blocked_warning to start the blocked task "
            "anyway (warn policy only; block still refuses)."
        )
    ),
]


@runtime.dispatch_errors
def do_list_tasks(
    client: DispatchClient,
    project_id: int,
    page: int = 1,
    limit: int = 20,
    *,
    status_id: list[int] | None = None,
    status_category: StatusCategory | None = None,
    assignee_id: int | None = None,
    assignee_me: bool = False,
    parent_task_id: int | None = None,
    top_level_only: bool = False,
    due: DueFilter | None = None,
    tag_id: list[int] | None = None,
    q: str | None = None,
    priority: list[TaskPriority] | None = None,
    due_before: str | None = None,
    due_after: str | None = None,
    start_before: str | None = None,
    start_after: str | None = None,
    created_by: int | None = None,
    created_me: bool = False,
    watcher_id: int | None = None,
    watcher_me: bool = False,
    completed: bool | None = None,
    is_milestone: bool | None = None,
    sort: TaskSort | None = None,
    custom_field_id: list[int] | None = None,
    custom_field_value: list[str] | None = None,
    custom_field_empty: list[int] | None = None,
    custom_sort: str | None = None,
) -> ListResult:
    # GET /projects/{id}/tasks paginates server-side with limit/offset
    # (no page param), so paged_offset maps page -> offset=(page-1)*limit.
    if assignee_me and assignee_id is not None:
        raise ValueError("assignee_id and assignee_me are mutually exclusive")
    if top_level_only and parent_task_id is not None:
        raise ValueError("parent_task_id and top_level_only are mutually exclusive")
    if created_me and created_by is not None:
        raise ValueError("created_by and created_me are mutually exclusive")
    if watcher_me and watcher_id is not None:
        raise ValueError("watcher_id and watcher_me are mutually exclusive")
    params: dict[str, Any] = {}
    if status_id:
        params["status_id"] = status_id
    if status_category is not None:
        params["status_category"] = status_category
    if assignee_me:
        params["assignee_id"] = "me"
    elif assignee_id is not None:
        params["assignee_id"] = str(assignee_id)
    if top_level_only:
        params["parent_task_id"] = "none"
    elif parent_task_id is not None:
        params["parent_task_id"] = str(parent_task_id)
    if due is not None:
        params["due"] = due
    if tag_id:
        params["tag_id"] = tag_id
    if q:
        params["q"] = q
    if priority:
        params["priority"] = priority
    if due_before is not None:
        params["due_before"] = due_before
    if due_after is not None:
        params["due_after"] = due_after
    if start_before is not None:
        params["start_before"] = start_before
    if start_after is not None:
        params["start_after"] = start_after
    if created_me:
        params["created_by"] = "me"
    elif created_by is not None:
        params["created_by"] = str(created_by)
    if watcher_me:
        params["watcher"] = "me"
    elif watcher_id is not None:
        params["watcher"] = str(watcher_id)
    if completed is not None:
        params["completed"] = completed
    if is_milestone is not None:
        params["is_milestone"] = is_milestone
    if sort is not None:
        params["sort"] = sort
    if custom_field_id:
        params["custom_field_id"] = custom_field_id
    if custom_field_value:
        params["custom_field_value"] = custom_field_value
    if custom_field_empty:
        params["custom_field_empty"] = custom_field_empty
    if custom_sort:
        params["custom_sort"] = custom_sort
    return paged_offset(
        client,
        "GET",
        f"/projects/{project_id}/tasks",
        params=params or None,
        page=page,
        limit=limit,
    )


@runtime.dispatch_errors
def do_get_task(client: DispatchClient, task_id: int) -> dict[str, Any]:
    return object_value(client.execute(Operations.TASKS_GET, path_params={"task_id": task_id}).data)


@runtime.dispatch_errors
def do_get_task_by_key(client: DispatchClient, project_id: int, key: str) -> dict[str, Any]:
    return one(client, "GET", f"/projects/{project_id}/tasks/key/{quote(key, safe='')}")


@runtime.dispatch_errors
def do_list_task_activity(
    client: DispatchClient, task_id: int, page: int = 1, limit: int = 20, after_id: int = 0
) -> ListResult:
    # Activity paginates with an after_id cursor (id ascending), not
    # offset; paged_cursor walks the cursor up to the requested page.
    return paged_cursor(
        client,
        "GET",
        f"/tasks/{task_id}/activity",
        page=page,
        limit=limit,
        cursor_param="after_id",
        cursor_start=after_id,
        descending=False,
    )


@runtime.dispatch_errors
def do_list_project_activity(
    client: DispatchClient, project_id: int, page: int = 1, limit: int = 20, after_id: int = 0
) -> ListResult:
    return paged_cursor(
        client,
        "GET",
        f"/projects/{project_id}/activity",
        page=page,
        limit=limit,
        cursor_param="after_id",
        cursor_start=after_id,
        descending=False,
    )


@runtime.dispatch_errors
def do_list_tags(
    client: DispatchClient, workspace_id: int, page: int = 1, limit: int = 20
) -> ListResult:
    # GET /workspaces/{id}/tags is unpaginated server-side.
    return paged_all(client, "GET", f"/workspaces/{workspace_id}/tags", page=page, limit=limit)


@runtime.dispatch_errors
def do_list_task_attachments(
    client: DispatchClient, task_id: int, page: int = 1, limit: int = 20
) -> ListResult:
    # Attachment metadata only (no download); unpaginated server-side.
    return paged_all(client, "GET", f"/tasks/{task_id}/attachments", page=page, limit=limit)


@runtime.tool(annotations=runtime.READ_ONLY)
def list_tasks(
    project_id: ProjectId,
    page: Page = 1,
    limit: Limit = 20,
    *,
    status_id: list[StatusId] | None = None,
    status_category: StatusCategory | None = None,
    assignee_id: UserId | None = None,
    assignee_me: bool = False,
    parent_task_id: TaskId | None = None,
    top_level_only: bool = False,
    due: DueFilter | None = None,
    tag_id: list[TagId] | None = None,
    q: str | None = None,
    priority: list[TaskPriority] | None = None,
    due_before: str | None = None,
    due_after: str | None = None,
    start_before: str | None = None,
    start_after: str | None = None,
    created_by: UserId | None = None,
    created_me: bool = False,
    watcher_id: UserId | None = None,
    watcher_me: bool = False,
    completed: bool | None = None,
    is_milestone: MilestoneFilter = None,
    sort: TaskSort | None = None,
    custom_field_id: list[CustomFieldId] | None = None,
    custom_field_value: list[str] | None = None,
    custom_field_empty: list[CustomFieldId] | None = None,
    custom_sort: str | None = None,
    detail: Detail = "detailed",
) -> ListResult:
    """List a project's tasks with filters (paginated). Not cross-project search or one task."""
    return do_list_tasks(
        runtime.get_client(),
        project_id,
        page,
        limit,
        status_id=status_id,
        status_category=status_category,
        assignee_id=assignee_id,
        assignee_me=assignee_me,
        parent_task_id=parent_task_id,
        top_level_only=top_level_only,
        due=due,
        tag_id=tag_id,
        q=q,
        priority=priority,
        due_before=due_before,
        due_after=due_after,
        start_before=start_before,
        start_after=start_after,
        created_by=created_by,
        created_me=created_me,
        watcher_id=watcher_id,
        watcher_me=watcher_me,
        completed=completed,
        is_milestone=is_milestone,
        sort=sort,
        custom_field_id=custom_field_id,
        custom_field_value=custom_field_value,
        custom_field_empty=custom_field_empty,
        custom_sort=custom_sort,
    )


@runtime.tool(annotations=runtime.READ_ONLY)
def get_task(
    task_id: TaskId,
    *,
    detail: Detail = "detailed",
) -> dict[str, Any]:
    """Get one task by id with subtasks/tags/relations. Not key lookup or listing."""
    return do_get_task(runtime.get_client(), task_id)


@runtime.tool(annotations=runtime.READ_ONLY)
def get_task_approval(
    task_id: TaskId,
    *,
    detail: Detail = "detailed",
) -> dict[str, Any]:
    """Get a task's approval state, votes and history. Not request/decide actions."""
    return one(runtime.get_client(), "GET", f"/tasks/{task_id}/approval")


@runtime.tool(annotations=runtime.READ_ONLY)
def list_approvals(
    state: ApprovalListState = "pending",
    approver_me: bool = False,
    approver_id: UserId | None = None,
    project_id: ProjectId | None = None,
    workspace_id: WorkspaceId | None = None,
    page: Page = 1,
    limit: Limit = 20,
    *,
    detail: Detail = "detailed",
) -> ListResult:
    """List approvals across visible projects. Not one task; use get_task_approval."""
    if approver_me and approver_id is not None:
        raise ValueError("approver_id and approver_me are mutually exclusive")
    params: dict[str, Any] = {"state": state}
    if approver_me:
        params["approver_id"] = "me"
    elif approver_id is not None:
        params["approver_id"] = str(approver_id)
    if project_id is not None:
        params["project_id"] = project_id
    if workspace_id is not None:
        params["workspace_id"] = workspace_id
    return paged_offset(
        runtime.get_client(), "GET", "/approvals", params=params, page=page, limit=limit
    )


@runtime.tool(annotations=runtime.READ_ONLY)
def get_task_by_key(
    project_id: ProjectId,
    key: TaskKey,
    *,
    detail: Detail = "detailed",
) -> dict[str, Any]:
    """Lite task lookup by project_id and key (DSP-123). Not full detail; use get_task."""
    return do_get_task_by_key(runtime.get_client(), project_id, key)


@runtime.tool(annotations=runtime.READ_ONLY)
def list_task_activity(
    task_id: TaskId,
    page: Page = 1,
    limit: Limit = 20,
    after_id: AfterId = 0,
    *,
    detail: Detail = "detailed",
) -> ListResult:
    """List one task's activity, oldest first. Not project history; use list_project_activity."""
    return do_list_task_activity(runtime.get_client(), task_id, page, limit, after_id)


@runtime.tool(annotations=runtime.READ_ONLY)
def list_project_activity(
    project_id: ProjectId,
    page: Page = 1,
    limit: Limit = 20,
    after_id: AfterId = 0,
    *,
    detail: Detail = "detailed",
) -> ListResult:
    """List project activity, oldest first. Not task history; use list_task_activity."""
    return do_list_project_activity(runtime.get_client(), project_id, page, limit, after_id)


@runtime.tool(annotations=runtime.READ_ONLY)
def list_tags(
    workspace_id: WorkspaceId,
    page: Page = 1,
    limit: Limit = 20,
    *,
    detail: Detail = "detailed",
) -> ListResult:
    """List workspace tags (paginated). Not custom fields; use list_workspace_custom_fields."""
    return do_list_tags(runtime.get_client(), workspace_id, page, limit)


@runtime.tool(annotations=runtime.READ_ONLY)
def list_task_attachments(
    task_id: TaskId,
    page: Page = 1,
    limit: Limit = 20,
    *,
    detail: Detail = "detailed",
) -> ListResult:
    """List task attachment metadata (no download). Not comments; use list_task_comments."""
    return do_list_task_attachments(runtime.get_client(), task_id, page, limit)


def _custom_field_value_rows(values: dict[str, Any]) -> list[dict[str, Any]]:
    """Convert an MCP field-id map into the API's [{field_id, value}] rows."""
    rows: list[dict[str, Any]] = []
    seen: set[int] = set()
    for raw_field_id, value in values.items():
        try:
            field_id = int(raw_field_id)
        except TypeError, ValueError:
            raise runtime.DispatchMcpError(
                "INVALID_INPUT",
                f"custom_field_values keys must be integer field ids, got {raw_field_id!r}",
            ) from None
        if field_id in seen:
            raise runtime.DispatchMcpError(
                "INVALID_INPUT", f"custom_field_values repeats field id {field_id}"
            )
        seen.add(field_id)
        rows.append({"field_id": field_id, "value": value})
    return rows


@runtime.tool(annotations=runtime.READ_ONLY)
def get_task_recurrence(
    task_id: TaskId,
    *,
    detail: Detail = "detailed",
) -> dict[str, Any]:
    """Get a task's recurrence rule (404 when it has none)."""
    return do_get_task_recurrence(runtime.get_client(), task_id)


@runtime.dispatch_errors
def do_create_task(
    client: DispatchClient,
    project_id: int,
    title: str,
    description_json: dict[str, Any] | None = None,
    status_id: int | None = None,
    board_id: int | None = None,
    parent_task_id: int | None = None,
    priority: TaskPriority | None = None,
    assignee_id: int | None = None,
    assignees: list[int] | None = None,
    due_date: str | None = None,
    start_date: str | None = None,
    estimate: int | None = None,
    reminder_lead_minutes: int | None = None,
    custom_fields: dict[str, Any] | None = None,
    custom_field_values: dict[str, Any] | None = None,
    is_milestone: bool | None = None,
    after_task_id: int | None = None,
    before_task_id: int | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    if idempotency_key is not None:
        idempotency.validate_key(idempotency_key)
    body: dict[str, Any] = {"title": title}
    if description_json is not None:
        body["description_json"] = description_json
    if status_id is not None:
        body["status_id"] = status_id
    if board_id is not None:
        body["board_id"] = board_id
    if parent_task_id is not None:
        body["parent_task_id"] = parent_task_id
    if priority is not None:
        body["priority"] = priority
    if assignee_id is not None:
        body["assignee_id"] = assignee_id
    if assignees is not None:
        body["assignees"] = assignees
    if due_date is not None:
        body["due_date"] = due_date
    if start_date is not None:
        body["start_date"] = start_date
    if estimate is not None:
        body["estimate"] = estimate
    if reminder_lead_minutes is not None:
        body["reminder_lead_minutes"] = reminder_lead_minutes
    if custom_fields is not None:
        body["custom_fields"] = custom_fields
    if custom_field_values is not None:
        body["custom_field_values"] = _custom_field_value_rows(custom_field_values)
    if is_milestone is not None:
        body["is_milestone"] = is_milestone
    if after_task_id is not None:
        body["after_task_id"] = after_task_id
    if before_task_id is not None:
        body["before_task_id"] = before_task_id
    return write(
        client,
        "POST",
        f"/projects/{project_id}/tasks",
        json=body,
        idempotency_key=idempotency_key,
    )


def _task_version(
    client: DispatchClient,
    task_id: int,
    version: int | None,
    current: dict[str, Any] | None = None,
) -> int:
    """Resolve the version to send: caller's when given, else fetch current.

    The API requires ``version`` on task patch/move (omitted/null fails
    closed with 409), so the helpers always send it: an explicit version
    passes through (a stale one surfaces the server's 409), and ``None``
    fetches the task's current version first (fetch-then-send).
    """
    if version is not None:
        return version
    fetched = (current if current is not None else one(client, "GET", f"/tasks/{task_id}")).get(
        "version"
    )
    if not isinstance(fetched, int) or isinstance(fetched, bool):
        raise ValueError("expected integer 'version' on the fetched task")
    return fetched


def _task_identity(task: dict[str, Any]) -> dict[str, Any]:
    """Stable identity fields used by plans and conflict messages."""
    keys = ("id", "key", "title", "status_id", "version", "updated_at")
    return {key: task[key] for key in keys if task.get(key) is not None}


def _task_conflict_state(task: dict[str, Any]) -> dict[str, Any]:
    """Identity fields safe to echo in an error (no user-authored text)."""
    keys = ("id", "key", "status_id", "version", "updated_at")
    return {key: task[key] for key in keys if task.get(key) is not None}


def _conflict_with_current_task(
    client: DispatchClient, task_id: int, exc: runtime.DispatchMcpError
) -> runtime.DispatchMcpError:
    """Re-read a task after a 409 so the model sees the current version.

    The current state deliberately carries no title/description: an error
    message is outside the untrusted-content fence, so it must not echo
    user-authored text that could contain instructions.
    """
    try:
        current = one(client, "GET", f"/tasks/{task_id}")
    except Exception:  # noqa: BLE001 - the original conflict is still useful
        return exc
    return runtime.DispatchMcpError(
        "CONFLICT",
        f"{exc.message}; current state: {safety.canonical(_task_conflict_state(current))}",
    )


@runtime.dispatch_errors
def do_update_task(
    client: DispatchClient,
    task_id: int,
    title: str | None = None,
    description_json: dict[str, Any] | None = None,
    priority: TaskPriority | None = None,
    assignee_id: int | None = None,
    assignees: list[int] | None = None,
    due_date: str | None = None,
    start_date: str | None = None,
    estimate: int | None = None,
    reminder_lead_minutes: int | None = None,
    clear_reminder_lead: bool = False,
    custom_fields: dict[str, Any] | None = None,
    custom_field_values: dict[str, Any] | None = None,
    status_id: int | None = None,
    is_milestone: bool | None = None,
    acknowledge_blockers: bool = False,
    after_task_id: int | None = None,
    before_task_id: int | None = None,
    version: int | None = None,
    expected_updated_at: str | None = None,
) -> dict[str, Any]:
    require_mutable(
        "update_task",
        title=title,
        description_json=description_json,
        priority=priority,
        assignee_id=assignee_id,
        assignees=assignees,
        due_date=due_date,
        start_date=start_date,
        estimate=estimate,
        reminder_lead_minutes=reminder_lead_minutes,
        clear_reminder_lead=clear_reminder_lead or None,
        custom_fields=custom_fields,
        custom_field_values=custom_field_values,
        status_id=status_id,
        is_milestone=is_milestone,
        after_task_id=after_task_id,
        before_task_id=before_task_id,
    )
    current = None
    if expected_updated_at is not None:
        current = one(client, "GET", f"/tasks/{task_id}")
        check_updated_at(current, expected_updated_at, "task")
    body: dict[str, Any] = {}
    if title is not None:
        body["title"] = title
    if description_json is not None:
        body["description_json"] = description_json
    if priority is not None:
        body["priority"] = priority
    if assignee_id is not None:
        body["assignee_id"] = assignee_id
    if assignees is not None:
        body["assignees"] = assignees
    if due_date is not None:
        body["due_date"] = due_date
    if start_date is not None:
        body["start_date"] = start_date
    if estimate is not None:
        body["estimate"] = estimate
    if clear_reminder_lead:
        body["reminder_lead_minutes"] = None
    elif reminder_lead_minutes is not None:
        body["reminder_lead_minutes"] = reminder_lead_minutes
    if custom_fields is not None:
        body["custom_fields"] = custom_fields
    if custom_field_values is not None:
        body["custom_field_values"] = _custom_field_value_rows(custom_field_values)
    if status_id is not None:
        body["status_id"] = status_id
    if is_milestone is not None:
        body["is_milestone"] = is_milestone
    if acknowledge_blockers:
        body["acknowledge_blockers"] = True
    if after_task_id is not None:
        body["after_task_id"] = after_task_id
    if before_task_id is not None:
        body["before_task_id"] = before_task_id
    body["version"] = _task_version(client, task_id, version, current)
    try:
        return write(client, "PATCH", f"/tasks/{task_id}", json=body)
    except runtime.DispatchMcpError as exc:
        if exc.code != "CONFLICT":
            raise
        raise _conflict_with_current_task(client, task_id, exc) from exc


@runtime.dispatch_errors
def do_move_task(
    client: DispatchClient,
    task_id: int,
    status_id: int,
    before_task_id: int | None = None,
    after_task_id: int | None = None,
    acknowledge_blockers: bool = False,
    version: int | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {"status_id": status_id}
    if acknowledge_blockers:
        body["acknowledge_blockers"] = True
    if before_task_id is not None:
        body["before_task_id"] = before_task_id
    if after_task_id is not None:
        body["after_task_id"] = after_task_id
    body["version"] = _task_version(client, task_id, version)
    try:
        return write(client, "POST", f"/tasks/{task_id}/move", json=body)
    except runtime.DispatchMcpError as exc:
        if exc.code != "CONFLICT":
            raise
        raise _conflict_with_current_task(client, task_id, exc) from exc


@runtime.dispatch_errors
def do_restore_task(client: DispatchClient, task_id: int) -> dict[str, Any]:
    return write(client, "POST", f"/tasks/{task_id}/restore")


@runtime.dispatch_errors
def do_duplicate_task(
    client: DispatchClient, task_id: int, idempotency_key: str | None = None
) -> dict[str, Any]:
    def call() -> dict[str, Any]:
        return write(client, "POST", f"/tasks/{task_id}/duplicate")

    return idempotency.run("duplicate_task", idempotency_key, {"task_id": task_id}, call)


def _task_plan_target(task: dict[str, Any]) -> dict[str, Any]:
    """Identity plus cheap impact counts for a task plan."""
    target = _task_identity(task)
    for key in ("subtask_total", "subtask_done", "attachment_count"):
        value = task.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            target[key] = value
    return target


def _delete_task_plan(client: DispatchClient, task_id: int) -> safety.Plan:
    task = one(client, "GET", f"/tasks/{task_id}")
    return safety.Plan(
        tool="delete_task",
        action="soft-delete task",
        arguments={"task_id": task_id},
        target=_task_plan_target(task),
        note="Soft delete: the task and its subtasks become inaccessible; rows are kept.",
    )


@runtime.dispatch_errors
def do_delete_task(
    client: DispatchClient,
    task_id: int,
    confirm: bool = False,
    dry_run: bool = False,
    plan_token: str | None = None,
) -> DeletedResult:
    gate = destructive_gate(
        "delete_task",
        confirm=confirm,
        dry_run=dry_run,
        plan_token=plan_token,
        plan=lambda: _delete_task_plan(client, task_id),
    )
    if gate is not None:
        return gate
    return deleted(client, "DELETE", f"/tasks/{task_id}")


@runtime.dispatch_errors
def do_bulk_update_tasks(
    client: DispatchClient,
    project_id: int,
    task_ids: list[int],
    *,
    status_id: int | None = None,
    assignee_id: int | None = None,
    priority: TaskPriority | None = None,
    due_date: str | None = None,
    start_date: str | None = None,
    add_tag_ids: list[int] | None = None,
    remove_tag_ids: list[int] | None = None,
    expected_version: int | None = None,
    acknowledge_blockers: bool = False,
) -> dict[str, Any]:
    # One operation over many tasks; the API answers per item
    # (success/conflict/error), so callers must read the results list.
    require_mutable(
        "bulk_update_tasks",
        status_id=status_id,
        assignee_id=assignee_id,
        priority=priority,
        due_date=due_date,
        start_date=start_date,
        add_tag_ids=add_tag_ids,
        remove_tag_ids=remove_tag_ids,
    )
    fields: dict[str, Any] = {}
    if status_id is not None:
        fields["status_id"] = status_id
    if assignee_id is not None:
        fields["assignee_id"] = assignee_id
    if priority is not None:
        fields["priority"] = priority
    if due_date is not None:
        fields["due_date"] = due_date
    if start_date is not None:
        fields["start_date"] = start_date
    if add_tag_ids:
        fields["add_tag_ids"] = add_tag_ids
    if remove_tag_ids:
        fields["remove_tag_ids"] = remove_tag_ids
    items: list[dict[str, Any]] = []
    for task_id in task_ids:
        item: dict[str, Any] = {"task_id": task_id, "expected_version": expected_version}
        if acknowledge_blockers:
            item["acknowledge_blockers"] = True
        items.append(item)
    body: dict[str, Any] = {"operation": "update", "items": items}
    if fields:
        body["fields"] = fields
    return write(client, "POST", f"/projects/{project_id}/tasks/bulk", json=body)


def _bulk_delete_plan(project_id: int, task_ids: list[int]) -> safety.Plan:
    return safety.Plan(
        tool="bulk_delete_tasks",
        action="soft-delete tasks",
        arguments={"project_id": project_id, "task_ids": task_ids},
        target={"project_id": project_id, "task_ids": sorted(task_ids)},
        affected_count=len(task_ids),
        note="Soft delete: the tasks become inaccessible; rows are kept and can be restored.",
    )


@runtime.dispatch_errors
def do_bulk_delete_tasks(
    client: DispatchClient,
    project_id: int,
    task_ids: list[int],
    confirm: bool = False,
    dry_run: bool = False,
    plan_token: str | None = None,
) -> dict[str, Any]:
    gate = destructive_gate(
        "bulk_delete_tasks",
        confirm=confirm,
        dry_run=dry_run,
        plan_token=plan_token,
        plan=lambda: _bulk_delete_plan(project_id, task_ids),
    )
    if gate is not None:
        return dict(gate)
    return write(
        client,
        "POST",
        f"/projects/{project_id}/tasks/bulk",
        json={"operation": "delete", "items": [{"task_id": task_id} for task_id in task_ids]},
    )


@runtime.dispatch_errors
def do_add_task_tag(client: DispatchClient, task_id: int, tag_id: int) -> SuccessResult:
    return success(client, "PUT", f"/tasks/{task_id}/tags/{tag_id}")


def _remove_task_tag_plan(client: DispatchClient, task_id: int, tag_id: int) -> safety.Plan:
    task = one(client, "GET", f"/tasks/{task_id}")
    raw_tags = task.get("tags")
    tags = raw_tags if isinstance(raw_tags, list) else []
    tag = next((item for item in tags if item.get("id") == tag_id), None)
    return safety.Plan(
        tool="remove_task_tag",
        action="detach tag from task",
        arguments={"task_id": task_id, "tag_id": tag_id},
        target={
            "task": _task_identity(task),
            "tag_id": tag_id,
            "tag": {"id": tag.get("id"), "name": tag.get("name")} if tag else None,
        },
        affected_count=1 if tag is not None else 0,
        note="Idempotent in the Dispatch API: an already-absent tag is a no-op.",
    )


@runtime.dispatch_errors
def do_remove_task_tag(
    client: DispatchClient,
    task_id: int,
    tag_id: int,
    confirm: bool = False,
    dry_run: bool = False,
    plan_token: str | None = None,
) -> DeletedResult:
    gate = destructive_gate(
        "remove_task_tag",
        confirm=confirm,
        dry_run=dry_run,
        plan_token=plan_token,
        plan=lambda: _remove_task_tag_plan(client, task_id, tag_id),
    )
    if gate is not None:
        return gate
    return deleted(client, "DELETE", f"/tasks/{task_id}/tags/{tag_id}")


@runtime.dispatch_errors
def do_add_task_watcher(client: DispatchClient, task_id: int, user_id: int) -> SuccessResult:
    return success(client, "PUT", f"/tasks/{task_id}/watchers/{user_id}")


def _remove_task_watcher_plan(client: DispatchClient, task_id: int, user_id: int) -> safety.Plan:
    task = one(client, "GET", f"/tasks/{task_id}")
    raw_watchers = task.get("watchers")
    watchers = raw_watchers if isinstance(raw_watchers, list) else []
    watcher = next((item for item in watchers if item.get("id") == user_id), None)
    return safety.Plan(
        tool="remove_task_watcher",
        action="remove watcher from task",
        arguments={"task_id": task_id, "user_id": user_id},
        target={
            "task": _task_identity(task),
            "user_id": user_id,
            "watcher": (
                {
                    "id": watcher.get("id"),
                    "username": watcher.get("username"),
                    "display_name": watcher.get("display_name"),
                }
                if watcher
                else None
            ),
        },
        affected_count=1 if watcher is not None else 0,
        note="Idempotent in the Dispatch API: an already-absent watcher is a no-op.",
    )


@runtime.dispatch_errors
def do_remove_task_watcher(
    client: DispatchClient,
    task_id: int,
    user_id: int,
    confirm: bool = False,
    dry_run: bool = False,
    plan_token: str | None = None,
) -> DeletedResult:
    gate = destructive_gate(
        "remove_task_watcher",
        confirm=confirm,
        dry_run=dry_run,
        plan_token=plan_token,
        plan=lambda: _remove_task_watcher_plan(client, task_id, user_id),
    )
    if gate is not None:
        return gate
    return deleted(client, "DELETE", f"/tasks/{task_id}/watchers/{user_id}")


@runtime.dispatch_errors
def do_add_task_assignee(client: DispatchClient, task_id: int, user_id: int) -> SuccessResult:
    return success(client, "PUT", f"/tasks/{task_id}/assignees/{user_id}")


def _assignee_user(entry: Any) -> dict[str, Any] | None:
    if not isinstance(entry, dict):
        return None
    user = entry.get("user")
    return user if isinstance(user, dict) else None


def _remove_task_assignee_plan(client: DispatchClient, task_id: int, user_id: int) -> safety.Plan:
    task = one(client, "GET", f"/tasks/{task_id}")
    raw_assignees = task.get("assignees")
    assignees = raw_assignees if isinstance(raw_assignees, list) else []
    assignee = next(
        (entry for entry in assignees if (_assignee_user(entry) or {}).get("id") == user_id),
        None,
    )
    user = _assignee_user(assignee) if assignee is not None else None
    return safety.Plan(
        tool="remove_task_assignee",
        action="remove assignee from task",
        arguments={"task_id": task_id, "user_id": user_id},
        target={
            "task": _task_identity(task),
            "user_id": user_id,
            "assignee": (
                {
                    "id": user.get("id"),
                    "username": user.get("username"),
                    "display_name": user.get("display_name"),
                    "is_primary": assignee.get("is_primary") if assignee else None,
                }
                if user is not None and assignee is not None
                else None
            ),
        },
        affected_count=1 if assignee is not None else 0,
        note="Idempotent in the Dispatch API: an already-absent assignee is a no-op.",
    )


@runtime.dispatch_errors
def do_remove_task_assignee(
    client: DispatchClient,
    task_id: int,
    user_id: int,
    confirm: bool = False,
    dry_run: bool = False,
    plan_token: str | None = None,
) -> DeletedResult:
    gate = destructive_gate(
        "remove_task_assignee",
        confirm=confirm,
        dry_run=dry_run,
        plan_token=plan_token,
        plan=lambda: _remove_task_assignee_plan(client, task_id, user_id),
    )
    if gate is not None:
        return gate
    return deleted(client, "DELETE", f"/tasks/{task_id}/assignees/{user_id}")


@runtime.dispatch_errors
def do_set_primary_assignee(client: DispatchClient, task_id: int, user_id: int) -> SuccessResult:
    return success(client, "POST", f"/tasks/{task_id}/assignees/{user_id}/primary")


@runtime.dispatch_errors
def do_create_task_relation(
    client: DispatchClient,
    task_id: int,
    related_task_id: int,
    relation: RelationKind,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    def call() -> dict[str, Any]:
        return write(
            client,
            "POST",
            f"/tasks/{task_id}/relations",
            json={"related_task_id": related_task_id, "relation": relation},
        )

    return idempotency.run(
        "create_task_relation",
        idempotency_key,
        {"task_id": task_id, "related_task_id": related_task_id, "relation": relation},
        call,
    )


def _delete_task_relation_plan(
    client: DispatchClient, task_id: int, relation_id: int
) -> safety.Plan:
    task = one(client, "GET", f"/tasks/{task_id}")
    raw_relations = task.get("relations")
    relations = raw_relations if isinstance(raw_relations, list) else []
    relation = next((item for item in relations if item.get("id") == relation_id), None)
    if relation is None:
        raise runtime.DispatchMcpError("NOT_FOUND", f"task {task_id} has no relation {relation_id}")
    return safety.Plan(
        tool="delete_task_relation",
        action="delete task relation",
        arguments={"task_id": task_id, "relation_id": relation_id},
        target={"task": _task_identity(task), "relation": relation},
    )


@runtime.dispatch_errors
def do_delete_task_relation(
    client: DispatchClient,
    task_id: int,
    relation_id: int,
    confirm: bool = False,
    dry_run: bool = False,
    plan_token: str | None = None,
) -> DeletedResult:
    gate = destructive_gate(
        "delete_task_relation",
        confirm=confirm,
        dry_run=dry_run,
        plan_token=plan_token,
        plan=lambda: _delete_task_relation_plan(client, task_id, relation_id),
    )
    if gate is not None:
        return gate
    return deleted(client, "DELETE", f"/tasks/{task_id}/relations/{relation_id}")


def _delete_attachment_plan(attachment_id: int) -> safety.Plan:
    return safety.Plan(
        tool="delete_attachment",
        action="delete attachment",
        arguments={"attachment_id": attachment_id},
        target={"attachment_id": attachment_id},
        note=(
            "No single-attachment GET exists, so only the id is previewed; the "
            "metadata row and the stored file are removed."
        ),
    )


@runtime.dispatch_errors
def do_delete_attachment(
    client: DispatchClient,
    attachment_id: int,
    confirm: bool = False,
    dry_run: bool = False,
    plan_token: str | None = None,
) -> DeletedResult:
    gate = destructive_gate(
        "delete_attachment",
        confirm=confirm,
        dry_run=dry_run,
        plan_token=plan_token,
        plan=lambda: _delete_attachment_plan(attachment_id),
    )
    if gate is not None:
        return gate
    return deleted(client, "DELETE", f"/attachments/{attachment_id}")


@runtime.dispatch_errors
def do_get_task_recurrence(client: DispatchClient, task_id: int) -> dict[str, Any]:
    return one(client, "GET", f"/tasks/{task_id}/recurrence")


@runtime.dispatch_errors
def do_set_task_recurrence(
    client: DispatchClient,
    task_id: int,
    *,
    rrule: str | None = None,
    freq: str | None = None,
    interval: int = 1,
    weekdays: list[int] | None = None,
    month_days: list[int] | None = None,
    until_date: str | None = None,
    timezone: str | None = None,
    version: int | None = None,
    expected_updated_at: str | None = None,
) -> dict[str, Any]:
    current = None
    if expected_updated_at is not None:
        current = one(client, "GET", f"/tasks/{task_id}")
        check_updated_at(current, expected_updated_at, "task")
    body: dict[str, Any] = {"version": _task_version(client, task_id, version, current)}
    if rrule is not None:
        body["rrule"] = rrule
    if freq is not None:
        body["freq"] = freq
    if interval != 1:
        body["interval"] = interval
    if weekdays:
        body["weekdays"] = weekdays
    if month_days:
        body["month_days"] = month_days
    if until_date is not None:
        body["until_date"] = until_date
    if timezone is not None:
        body["timezone"] = timezone
    return write(client, "PUT", f"/tasks/{task_id}/recurrence", json=body)


def _delete_task_recurrence_plan(client: DispatchClient, task_id: int) -> safety.Plan:
    task = one(client, "GET", f"/tasks/{task_id}")
    return safety.Plan(
        tool="delete_task_recurrence",
        action="remove task recurrence rule",
        arguments={"task_id": task_id, "version": task.get("version")},
        target=_task_plan_target(task),
        note="The series stops; already generated occurrences are kept.",
    )


@runtime.dispatch_errors
def do_delete_task_recurrence(
    client: DispatchClient,
    task_id: int,
    version: int | None = None,
    confirm: bool = False,
    dry_run: bool = False,
    plan_token: str | None = None,
) -> DeletedResult:
    gate = destructive_gate(
        "delete_task_recurrence",
        confirm=confirm,
        dry_run=dry_run,
        plan_token=plan_token,
        plan=lambda: _delete_task_recurrence_plan(client, task_id),
    )
    if gate is not None:
        return gate
    return deleted(
        client,
        "DELETE",
        f"/tasks/{task_id}/recurrence",
        params={"version": _task_version(client, task_id, version)},
    )


def _register_create_task() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def create_task(
        project_id: ProjectId,
        title: str,
        description_json: dict[str, Any] | None = None,
        status_id: StatusId | None = None,
        board_id: BoardId | None = None,
        parent_task_id: TaskId | None = None,
        priority: TaskPriority | None = None,
        assignee_id: UserId | None = None,
        assignees: AssigneeIds = None,
        due_date: str | None = None,
        start_date: str | None = None,
        estimate: int | None = None,
        reminder_lead_minutes: int | None = None,
        custom_fields: dict[str, Any] | None = None,
        custom_field_values: CustomFieldValues = None,
        is_milestone: MilestoneFlag = None,
        after_task_id: TaskId | None = None,
        before_task_id: TaskId | None = None,
        idempotency_key: IdempotencyKey = None,
    ) -> dict[str, Any]:
        """Create a task (custom_field_values map). Not templates; see instantiate_task_template."""
        return do_create_task(
            runtime.get_client(),
            project_id,
            title,
            description_json=description_json,
            status_id=status_id,
            board_id=board_id,
            parent_task_id=parent_task_id,
            priority=priority,
            assignee_id=assignee_id,
            assignees=assignees,
            due_date=due_date,
            start_date=start_date,
            estimate=estimate,
            reminder_lead_minutes=reminder_lead_minutes,
            custom_fields=custom_fields,
            custom_field_values=custom_field_values,
            is_milestone=is_milestone,
            after_task_id=after_task_id,
            before_task_id=before_task_id,
            idempotency_key=idempotency_key,
        )


def _register_update_task() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def update_task(
        task_id: TaskId,
        title: str | None = None,
        description_json: dict[str, Any] | None = None,
        priority: TaskPriority | None = None,
        assignee_id: UserId | None = None,
        assignees: AssigneeIds = None,
        due_date: str | None = None,
        start_date: str | None = None,
        estimate: int | None = None,
        reminder_lead_minutes: int | None = None,
        clear_reminder_lead: bool = False,
        custom_fields: dict[str, Any] | None = None,
        custom_field_values: CustomFieldValues = None,
        status_id: StatusId | None = None,
        is_milestone: MilestoneFlag = None,
        acknowledge_blockers: AcknowledgeBlockers = False,
        after_task_id: TaskId | None = None,
        before_task_id: TaskId | None = None,
        version: int | None = None,
        expected_updated_at: ExpectedUpdatedAt = None,
    ) -> dict[str, Any]:
        """Patch task fields (>=1; omitted unchanged). For moves use move_task."""
        return do_update_task(
            runtime.get_client(),
            task_id,
            title=title,
            description_json=description_json,
            priority=priority,
            assignee_id=assignee_id,
            assignees=assignees,
            due_date=due_date,
            start_date=start_date,
            estimate=estimate,
            reminder_lead_minutes=reminder_lead_minutes,
            clear_reminder_lead=clear_reminder_lead,
            custom_fields=custom_fields,
            custom_field_values=custom_field_values,
            status_id=status_id,
            is_milestone=is_milestone,
            acknowledge_blockers=acknowledge_blockers,
            after_task_id=after_task_id,
            before_task_id=before_task_id,
            version=version,
            expected_updated_at=expected_updated_at,
        )


def _register_move_task() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def move_task(
        task_id: TaskId,
        status_id: StatusId,
        before_task_id: TaskId | None = None,
        after_task_id: TaskId | None = None,
        acknowledge_blockers: AcknowledgeBlockers = False,
        version: int | None = None,
    ) -> dict[str, Any]:
        """Move a task to a status/position. Not field edits; use update_task."""
        return do_move_task(
            runtime.get_client(),
            task_id,
            status_id,
            before_task_id=before_task_id,
            after_task_id=after_task_id,
            acknowledge_blockers=acknowledge_blockers,
            version=version,
        )


def _register_restore_task() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def restore_task(task_id: TaskId) -> dict[str, Any]:
        """Restore a soft-deleted task (returns task)."""
        return do_restore_task(runtime.get_client(), task_id)


def _register_duplicate_task() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def duplicate_task(task_id: TaskId, idempotency_key: IdempotencyKey = None) -> dict[str, Any]:
        """Duplicate a task as a new task. Not templates; use instantiate_task_template."""
        return do_duplicate_task(runtime.get_client(), task_id, idempotency_key)


def _register_delete_task() -> None:
    @runtime.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def delete_task(
        task_id: TaskId,
        confirm: Confirm = False,
        dry_run: DestructiveDryRun = False,
        plan_token: PlanToken = None,
    ) -> DeletedResult:
        """Soft-delete a task; dry_run previews, confirm=true applies."""
        return do_delete_task(runtime.get_client(), task_id, confirm, dry_run, plan_token)


def _register_bulk_update_tasks() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def bulk_update_tasks(
        project_id: ProjectId,
        task_ids: list[TaskId],
        status_id: StatusId | None = None,
        assignee_id: UserId | None = None,
        priority: TaskPriority | None = None,
        due_date: str | None = None,
        start_date: str | None = None,
        add_tag_ids: list[TagId] | None = None,
        remove_tag_ids: list[TagId] | None = None,
        expected_version: int | None = None,
        acknowledge_blockers: bool = False,
    ) -> dict[str, Any]:
        """Update many tasks at once (per-item results). Not single edit; use update_task."""
        return do_bulk_update_tasks(
            runtime.get_client(),
            project_id,
            task_ids,
            status_id=status_id,
            assignee_id=assignee_id,
            priority=priority,
            due_date=due_date,
            start_date=start_date,
            add_tag_ids=add_tag_ids,
            remove_tag_ids=remove_tag_ids,
            expected_version=expected_version,
            acknowledge_blockers=acknowledge_blockers,
        )


def _register_bulk_delete_tasks() -> None:
    @runtime.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def bulk_delete_tasks(
        project_id: ProjectId,
        task_ids: list[TaskId],
        confirm: Confirm = False,
        dry_run: DestructiveDryRun = False,
        plan_token: PlanToken = None,
    ) -> dict[str, Any]:
        """Soft-delete many tasks (dry_run previews; confirm=true). Not delete_task."""
        return do_bulk_delete_tasks(
            runtime.get_client(), project_id, task_ids, confirm, dry_run, plan_token
        )


def _register_add_task_tag() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE_IDEMPOTENT)
    def add_task_tag(task_id: TaskId, tag_id: TagId) -> SuccessResult:
        """Attach a workspace tag to a task (idempotent)."""
        return do_add_task_tag(runtime.get_client(), task_id, tag_id)


def _register_remove_task_tag() -> None:
    @runtime.tool(annotations=runtime.WRITE_DESTRUCTIVE_IDEMPOTENT)
    def remove_task_tag(
        task_id: TaskId,
        tag_id: TagId,
        confirm: Confirm = False,
        dry_run: DestructiveDryRun = False,
        plan_token: PlanToken = None,
    ) -> DeletedResult:
        """Detach a tag (idempotent); dry_run previews, confirm=true applies."""
        return do_remove_task_tag(
            runtime.get_client(), task_id, tag_id, confirm, dry_run, plan_token
        )


def _register_add_task_watcher() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE_IDEMPOTENT)
    def add_task_watcher(task_id: TaskId, user_id: UserId) -> SuccessResult:
        """Add a user as a task watcher (idempotent)."""
        return do_add_task_watcher(runtime.get_client(), task_id, user_id)


def _register_remove_task_watcher() -> None:
    @runtime.tool(annotations=runtime.WRITE_DESTRUCTIVE_IDEMPOTENT)
    def remove_task_watcher(
        task_id: TaskId,
        user_id: UserId,
        confirm: Confirm = False,
        dry_run: DestructiveDryRun = False,
        plan_token: PlanToken = None,
    ) -> DeletedResult:
        """Remove a watcher (idempotent); dry_run previews, confirm=true applies."""
        return do_remove_task_watcher(
            runtime.get_client(), task_id, user_id, confirm, dry_run, plan_token
        )


def _register_add_task_assignee() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE_IDEMPOTENT)
    def add_task_assignee(task_id: TaskId, user_id: UserId) -> SuccessResult:
        """Add an assignee to a task (idempotent)."""
        return do_add_task_assignee(runtime.get_client(), task_id, user_id)


def _register_remove_task_assignee() -> None:
    @runtime.tool(annotations=runtime.WRITE_DESTRUCTIVE_IDEMPOTENT)
    def remove_task_assignee(
        task_id: TaskId,
        user_id: UserId,
        confirm: Confirm = False,
        dry_run: DestructiveDryRun = False,
        plan_token: PlanToken = None,
    ) -> DeletedResult:
        """Remove an assignee (idempotent); dry_run previews, confirm=true applies."""
        return do_remove_task_assignee(
            runtime.get_client(), task_id, user_id, confirm, dry_run, plan_token
        )


def _register_set_primary_assignee() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE_IDEMPOTENT)
    def set_primary_assignee(task_id: TaskId, user_id: UserId) -> SuccessResult:
        """Mark an assignee as primary (mirrors the task's assignee_id)."""
        return do_set_primary_assignee(runtime.get_client(), task_id, user_id)


def _register_create_task_relation() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def create_task_relation(
        task_id: TaskId,
        related_task_id: TaskId,
        relation: RelationKind,
        idempotency_key: IdempotencyKey = None,
    ) -> dict[str, Any]:
        """Link two tasks (blocks or related; returns resolved relation)."""
        return do_create_task_relation(
            runtime.get_client(), task_id, related_task_id, relation, idempotency_key
        )


def _register_delete_task_relation() -> None:
    @runtime.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def delete_task_relation(
        task_id: TaskId,
        relation_id: RelationId,
        confirm: Confirm = False,
        dry_run: DestructiveDryRun = False,
        plan_token: PlanToken = None,
    ) -> DeletedResult:
        """Delete a relation; dry_run previews, confirm=true applies."""
        return do_delete_task_relation(
            runtime.get_client(), task_id, relation_id, confirm, dry_run, plan_token
        )


def _register_set_task_recurrence() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE_IDEMPOTENT)
    def set_task_recurrence(
        task_id: TaskId,
        rrule: RruleText | None = None,
        freq: RecurrenceFrequency | None = None,
        interval: int = 1,
        weekdays: list[int] | None = None,
        month_days: list[int] | None = None,
        until_date: str | None = None,
        timezone: str | None = None,
        version: int | None = None,
        expected_updated_at: ExpectedUpdatedAt = None,
    ) -> dict[str, Any]:
        """Create or replace a task's recurrence rule (idempotent; version defaults to current)."""
        return do_set_task_recurrence(
            runtime.get_client(),
            task_id,
            rrule=rrule,
            freq=freq,
            interval=interval,
            weekdays=weekdays,
            month_days=month_days,
            until_date=until_date,
            timezone=timezone,
            version=version,
            expected_updated_at=expected_updated_at,
        )


def _register_delete_task_recurrence() -> None:
    @runtime.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def delete_task_recurrence(
        task_id: TaskId,
        confirm: Confirm = False,
        version: int | None = None,
        dry_run: DestructiveDryRun = False,
        plan_token: PlanToken = None,
    ) -> DeletedResult:
        """Remove a task's recurrence rule; dry_run previews, confirm=true applies."""
        return do_delete_task_recurrence(
            runtime.get_client(), task_id, version, confirm, dry_run, plan_token
        )


def _register_delete_attachment() -> None:
    @runtime.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def delete_attachment(
        attachment_id: AttachmentId,
        confirm: Confirm = False,
        dry_run: DestructiveDryRun = False,
        plan_token: PlanToken = None,
    ) -> DeletedResult:
        """Delete one attachment; dry_run previews, confirm=true applies."""
        return do_delete_attachment(
            runtime.get_client(), attachment_id, confirm, dry_run, plan_token
        )


@runtime.dispatch_errors
def do_request_task_approval(
    client: DispatchClient,
    task_id: int,
    approver_ids: list[int],
    version: int,
    policy: ApprovalPolicy = "any",
    note: str | None = None,
) -> dict[str, Any]:
    return write(
        client,
        "POST",
        f"/tasks/{task_id}/approval/request",
        json={
            "approver_ids": approver_ids,
            "policy": policy,
            "note": note,
            "expected_version": version,
        },
    )


@runtime.dispatch_errors
def do_decide_task_approval(
    client: DispatchClient,
    task_id: int,
    decision: ApprovalDecisionKind,
    version: int,
    note: str | None = None,
) -> dict[str, Any]:
    return write(
        client,
        "POST",
        f"/tasks/{task_id}/approval/decide",
        json={"decision": decision, "note": note, "expected_version": version},
    )


@runtime.dispatch_errors
def do_cancel_task_approval(
    client: DispatchClient, task_id: int, version: int, note: str | None = None
) -> dict[str, Any]:
    return write(
        client,
        "POST",
        f"/tasks/{task_id}/approval/cancel",
        json={"note": note, "expected_version": version},
    )


def _register_request_task_approval() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def request_task_approval(
        task_id: TaskId,
        approver_ids: ApproverIds,
        version: ApprovalVersion,
        policy: ApprovalPolicy = "any",
        note: ApprovalNote = None,
    ) -> dict[str, Any]:
        """Request approval from project members (task version). Not decide/cancel."""
        return do_request_task_approval(
            runtime.get_client(), task_id, approver_ids, version, policy, note
        )


def _register_decide_task_approval() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def decide_task_approval(
        task_id: TaskId,
        decision: ApprovalDecisionKind,
        version: ApprovalVersion,
        note: ApprovalNote = None,
    ) -> dict[str, Any]:
        """Record a decision (approve/request changes/reject). Not request/cancel."""
        return do_decide_task_approval(runtime.get_client(), task_id, decision, version, note)


def _register_cancel_task_approval() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def cancel_task_approval(
        task_id: TaskId,
        version: ApprovalVersion,
        note: ApprovalNote = None,
    ) -> dict[str, Any]:
        """Cancel a pending approval (requester, creator or admin). Not decide."""
        return do_cancel_task_approval(runtime.get_client(), task_id, version, note)


_WRITE_REGISTRARS = (
    _register_bulk_delete_tasks,
    _register_bulk_update_tasks,
    _register_create_task,
    _register_update_task,
    _register_move_task,
    _register_restore_task,
    _register_duplicate_task,
    _register_delete_task,
    _register_add_task_tag,
    _register_remove_task_tag,
    _register_add_task_watcher,
    _register_remove_task_watcher,
    _register_add_task_assignee,
    _register_remove_task_assignee,
    _register_set_primary_assignee,
    _register_create_task_relation,
    _register_delete_task_relation,
    _register_set_task_recurrence,
    _register_delete_task_recurrence,
    _register_delete_attachment,
    _register_request_task_approval,
    _register_decide_task_approval,
    _register_cancel_task_approval,
)


def register_writes() -> None:
    """Register this domain's write tools (idempotency is handled centrally)."""
    for register in _WRITE_REGISTRARS:
        register()


__all__ = [
    "RelationKind",
    "TaskPriority",
    "do_add_task_assignee",
    "do_add_task_tag",
    "do_add_task_watcher",
    "do_bulk_delete_tasks",
    "do_bulk_update_tasks",
    "do_create_task",
    "do_create_task_relation",
    "do_delete_attachment",
    "do_cancel_task_approval",
    "do_decide_task_approval",
    "do_delete_task",
    "do_delete_task_recurrence",
    "do_delete_task_relation",
    "do_duplicate_task",
    "do_get_task",
    "do_get_task_by_key",
    "do_get_task_recurrence",
    "do_list_project_activity",
    "do_list_tags",
    "do_list_task_activity",
    "do_list_task_attachments",
    "do_list_tasks",
    "do_move_task",
    "do_remove_task_assignee",
    "do_remove_task_tag",
    "do_remove_task_watcher",
    "do_request_task_approval",
    "do_restore_task",
    "do_set_primary_assignee",
    "do_set_task_recurrence",
    "do_update_task",
    "get_task",
    "get_task_approval",
    "get_task_by_key",
    "get_task_recurrence",
    "list_approvals",
    "list_project_activity",
    "list_tags",
    "list_task_activity",
    "list_task_attachments",
    "list_tasks",
    "register_writes",
]
