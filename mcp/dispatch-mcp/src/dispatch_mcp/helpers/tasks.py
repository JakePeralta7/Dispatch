"""Task read tools (list/get/by-key/activity), tags and attachment lists."""

from __future__ import annotations

from typing import Annotated, Any, Literal
from urllib.parse import quote

from pydantic import Field

from dispatch_mcp import runtime
from dispatch_mcp.client import DispatchClient
from dispatch_mcp.helpers._shared import (
    deleted,
    one,
    paged_all,
    paged_cursor,
    paged_offset,
    success,
    write,
)
from dispatch_mcp.operations import Operations
from dispatch_mcp.results import DeletedResult, ListResult, SuccessResult, object_value
from dispatch_mcp.schema import (
    AttachmentId,
    BoardId,
    Confirm,
    Limit,
    Page,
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
AfterId = Annotated[
    int,
    Field(
        description="Activity cursor: return only entries with an id greater than this.",
        ge=0,
    ),
]


@runtime.dispatch_errors
def do_list_tasks(
    client: DispatchClient,
    project_id: int,
    page: int = 1,
    limit: int = 50,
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
) -> ListResult:
    # GET /projects/{id}/tasks paginates server-side with limit/offset
    # (no page param), so paged_offset maps page -> offset=(page-1)*limit.
    if assignee_me and assignee_id is not None:
        raise ValueError("assignee_id and assignee_me are mutually exclusive")
    if top_level_only and parent_task_id is not None:
        raise ValueError("parent_task_id and top_level_only are mutually exclusive")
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
    client: DispatchClient, task_id: int, page: int = 1, limit: int = 50, after_id: int = 0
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
    client: DispatchClient, project_id: int, page: int = 1, limit: int = 50, after_id: int = 0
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
    client: DispatchClient, workspace_id: int, page: int = 1, limit: int = 50
) -> ListResult:
    # GET /workspaces/{id}/tags is unpaginated server-side.
    return paged_all(client, "GET", f"/workspaces/{workspace_id}/tags", page=page, limit=limit)


@runtime.dispatch_errors
def do_list_task_attachments(
    client: DispatchClient, task_id: int, page: int = 1, limit: int = 50
) -> ListResult:
    # Attachment metadata only (no download); unpaginated server-side.
    return paged_all(client, "GET", f"/tasks/{task_id}/attachments", page=page, limit=limit)


@runtime.mcp.tool(annotations=runtime.READ_ONLY)
def list_tasks(
    project_id: ProjectId,
    page: Page = 1,
    limit: Limit = 50,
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
) -> ListResult:
    """List a project's tasks with API filters (paginated ListResult)."""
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
    )


@runtime.mcp.tool(annotations=runtime.READ_ONLY)
def get_task(task_id: TaskId) -> dict[str, Any]:
    """Get one task by id, with subtasks/watchers/tags/relations (TaskDetail)."""
    return do_get_task(runtime.get_client(), task_id)


@runtime.mcp.tool(annotations=runtime.READ_ONLY)
def get_task_by_key(project_id: ProjectId, key: TaskKey) -> dict[str, Any]:
    """Get a lite task summary by project id and key (e.g. DSP-123)."""
    return do_get_task_by_key(runtime.get_client(), project_id, key)


@runtime.mcp.tool(annotations=runtime.READ_ONLY)
def list_task_activity(
    task_id: TaskId, page: Page = 1, limit: Limit = 50, after_id: AfterId = 0
) -> ListResult:
    """List one task's activity, oldest first (paginated ListResult)."""
    return do_list_task_activity(runtime.get_client(), task_id, page, limit, after_id)


@runtime.mcp.tool(annotations=runtime.READ_ONLY)
def list_project_activity(
    project_id: ProjectId, page: Page = 1, limit: Limit = 50, after_id: AfterId = 0
) -> ListResult:
    """List a project's activity, oldest first (paginated ListResult)."""
    return do_list_project_activity(runtime.get_client(), project_id, page, limit, after_id)


@runtime.mcp.tool(annotations=runtime.READ_ONLY)
def list_tags(workspace_id: WorkspaceId, page: Page = 1, limit: Limit = 50) -> ListResult:
    """List a workspace's tags (paginated ListResult; sliced client-side)."""
    return do_list_tags(runtime.get_client(), workspace_id, page, limit)


@runtime.mcp.tool(annotations=runtime.READ_ONLY)
def list_task_attachments(task_id: TaskId, page: Page = 1, limit: Limit = 50) -> ListResult:
    """List a task's attachment metadata (paginated ListResult; no download)."""
    return do_list_task_attachments(runtime.get_client(), task_id, page, limit)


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
    due_date: str | None = None,
    start_date: str | None = None,
    estimate: int | None = None,
    custom_fields: dict[str, Any] | None = None,
    after_task_id: int | None = None,
    before_task_id: int | None = None,
) -> dict[str, Any]:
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
    if due_date is not None:
        body["due_date"] = due_date
    if start_date is not None:
        body["start_date"] = start_date
    if estimate is not None:
        body["estimate"] = estimate
    if custom_fields is not None:
        body["custom_fields"] = custom_fields
    if after_task_id is not None:
        body["after_task_id"] = after_task_id
    if before_task_id is not None:
        body["before_task_id"] = before_task_id
    return write(client, "POST", f"/projects/{project_id}/tasks", json=body)


def _task_version(client: DispatchClient, task_id: int, version: int | None) -> int:
    """Resolve the version to send: caller's when given, else fetch current.

    The API requires ``version`` on task patch/move (omitted/null fails
    closed with 409), so the helpers always send it: an explicit version
    passes through (a stale one surfaces the server's 409), and ``None``
    fetches the task's current version first (fetch-then-send).
    """
    if version is not None:
        return version
    fetched = one(client, "GET", f"/tasks/{task_id}").get("version")
    if not isinstance(fetched, int) or isinstance(fetched, bool):
        raise ValueError("expected integer 'version' on the fetched task")
    return fetched


@runtime.dispatch_errors
def do_update_task(
    client: DispatchClient,
    task_id: int,
    title: str | None = None,
    description_json: dict[str, Any] | None = None,
    priority: TaskPriority | None = None,
    assignee_id: int | None = None,
    due_date: str | None = None,
    start_date: str | None = None,
    estimate: int | None = None,
    custom_fields: dict[str, Any] | None = None,
    status_id: int | None = None,
    after_task_id: int | None = None,
    before_task_id: int | None = None,
    version: int | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {}
    if title is not None:
        body["title"] = title
    if description_json is not None:
        body["description_json"] = description_json
    if priority is not None:
        body["priority"] = priority
    if assignee_id is not None:
        body["assignee_id"] = assignee_id
    if due_date is not None:
        body["due_date"] = due_date
    if start_date is not None:
        body["start_date"] = start_date
    if estimate is not None:
        body["estimate"] = estimate
    if custom_fields is not None:
        body["custom_fields"] = custom_fields
    if status_id is not None:
        body["status_id"] = status_id
    if after_task_id is not None:
        body["after_task_id"] = after_task_id
    if before_task_id is not None:
        body["before_task_id"] = before_task_id
    body["version"] = _task_version(client, task_id, version)
    return write(client, "PATCH", f"/tasks/{task_id}", json=body)


@runtime.dispatch_errors
def do_move_task(
    client: DispatchClient,
    task_id: int,
    status_id: int,
    before_task_id: int | None = None,
    after_task_id: int | None = None,
    version: int | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {"status_id": status_id}
    if before_task_id is not None:
        body["before_task_id"] = before_task_id
    if after_task_id is not None:
        body["after_task_id"] = after_task_id
    body["version"] = _task_version(client, task_id, version)
    return write(client, "POST", f"/tasks/{task_id}/move", json=body)


@runtime.dispatch_errors
def do_restore_task(client: DispatchClient, task_id: int) -> dict[str, Any]:
    return write(client, "POST", f"/tasks/{task_id}/restore")


@runtime.dispatch_errors
def do_duplicate_task(client: DispatchClient, task_id: int) -> dict[str, Any]:
    return write(client, "POST", f"/tasks/{task_id}/duplicate")


@runtime.dispatch_errors
def do_delete_task(client: DispatchClient, task_id: int, confirm: bool = False) -> DeletedResult:
    runtime.require_confirm(confirm, "delete_task")
    return deleted(client, "DELETE", f"/tasks/{task_id}")


@runtime.dispatch_errors
def do_add_task_tag(client: DispatchClient, task_id: int, tag_id: int) -> SuccessResult:
    return success(client, "PUT", f"/tasks/{task_id}/tags/{tag_id}")


@runtime.dispatch_errors
def do_remove_task_tag(
    client: DispatchClient, task_id: int, tag_id: int, confirm: bool = False
) -> DeletedResult:
    runtime.require_confirm(confirm, "remove_task_tag")
    return deleted(client, "DELETE", f"/tasks/{task_id}/tags/{tag_id}")


@runtime.dispatch_errors
def do_add_task_watcher(client: DispatchClient, task_id: int, user_id: int) -> SuccessResult:
    return success(client, "PUT", f"/tasks/{task_id}/watchers/{user_id}")


@runtime.dispatch_errors
def do_remove_task_watcher(
    client: DispatchClient, task_id: int, user_id: int, confirm: bool = False
) -> DeletedResult:
    runtime.require_confirm(confirm, "remove_task_watcher")
    return deleted(client, "DELETE", f"/tasks/{task_id}/watchers/{user_id}")


@runtime.dispatch_errors
def do_create_task_relation(
    client: DispatchClient,
    task_id: int,
    related_task_id: int,
    relation: RelationKind,
) -> dict[str, Any]:
    return write(
        client,
        "POST",
        f"/tasks/{task_id}/relations",
        json={"related_task_id": related_task_id, "relation": relation},
    )


@runtime.dispatch_errors
def do_delete_task_relation(
    client: DispatchClient, task_id: int, relation_id: int, confirm: bool = False
) -> DeletedResult:
    runtime.require_confirm(confirm, "delete_task_relation")
    return deleted(client, "DELETE", f"/tasks/{task_id}/relations/{relation_id}")


@runtime.dispatch_errors
def do_delete_attachment(
    client: DispatchClient, attachment_id: int, confirm: bool = False
) -> DeletedResult:
    runtime.require_confirm(confirm, "delete_attachment")
    return deleted(client, "DELETE", f"/attachments/{attachment_id}")


def _register_create_task() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_SAFE)
    def create_task(
        project_id: ProjectId,
        title: str,
        description_json: dict[str, Any] | None = None,
        status_id: StatusId | None = None,
        board_id: BoardId | None = None,
        parent_task_id: TaskId | None = None,
        priority: TaskPriority | None = None,
        assignee_id: UserId | None = None,
        due_date: str | None = None,
        start_date: str | None = None,
        estimate: int | None = None,
        custom_fields: dict[str, Any] | None = None,
        after_task_id: TaskId | None = None,
        before_task_id: TaskId | None = None,
    ) -> dict[str, Any]:
        """Create a task in a project (returns task; None fields omitted)."""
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
            due_date=due_date,
            start_date=start_date,
            estimate=estimate,
            custom_fields=custom_fields,
            after_task_id=after_task_id,
            before_task_id=before_task_id,
        )


def _register_update_task() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_SAFE)
    def update_task(
        task_id: TaskId,
        title: str | None = None,
        description_json: dict[str, Any] | None = None,
        priority: TaskPriority | None = None,
        assignee_id: UserId | None = None,
        due_date: str | None = None,
        start_date: str | None = None,
        estimate: int | None = None,
        custom_fields: dict[str, Any] | None = None,
        status_id: StatusId | None = None,
        after_task_id: TaskId | None = None,
        before_task_id: TaskId | None = None,
        version: int | None = None,
    ) -> dict[str, Any]:
        """Patch a task; ``version`` defaults to current when omitted."""
        return do_update_task(
            runtime.get_client(),
            task_id,
            title=title,
            description_json=description_json,
            priority=priority,
            assignee_id=assignee_id,
            due_date=due_date,
            start_date=start_date,
            estimate=estimate,
            custom_fields=custom_fields,
            status_id=status_id,
            after_task_id=after_task_id,
            before_task_id=before_task_id,
            version=version,
        )


def _register_move_task() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_SAFE)
    def move_task(
        task_id: TaskId,
        status_id: StatusId,
        before_task_id: TaskId | None = None,
        after_task_id: TaskId | None = None,
        version: int | None = None,
    ) -> dict[str, Any]:
        """Move a task; ``version`` defaults to current when omitted."""
        return do_move_task(
            runtime.get_client(),
            task_id,
            status_id,
            before_task_id=before_task_id,
            after_task_id=after_task_id,
            version=version,
        )


def _register_restore_task() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_SAFE)
    def restore_task(task_id: TaskId) -> dict[str, Any]:
        """Restore a soft-deleted task (returns task)."""
        return do_restore_task(runtime.get_client(), task_id)


def _register_duplicate_task() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_SAFE)
    def duplicate_task(task_id: TaskId) -> dict[str, Any]:
        """Duplicate a task's fields into a new task (returns new task)."""
        return do_duplicate_task(runtime.get_client(), task_id)


def _register_delete_task() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def delete_task(task_id: TaskId, confirm: Confirm = False) -> DeletedResult:
        """Soft-delete a task (requires confirm=true)."""
        return do_delete_task(runtime.get_client(), task_id, confirm)


def _register_add_task_tag() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_SAFE)
    def add_task_tag(task_id: TaskId, tag_id: TagId) -> SuccessResult:
        """Attach a workspace tag to a task (idempotent)."""
        return do_add_task_tag(runtime.get_client(), task_id, tag_id)


def _register_remove_task_tag() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def remove_task_tag(task_id: TaskId, tag_id: TagId, confirm: Confirm = False) -> DeletedResult:
        """Detach a tag from a task (requires confirm=true)."""
        return do_remove_task_tag(runtime.get_client(), task_id, tag_id, confirm)


def _register_add_task_watcher() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_SAFE)
    def add_task_watcher(task_id: TaskId, user_id: UserId) -> SuccessResult:
        """Add a user as a task watcher (idempotent)."""
        return do_add_task_watcher(runtime.get_client(), task_id, user_id)


def _register_remove_task_watcher() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def remove_task_watcher(
        task_id: TaskId, user_id: UserId, confirm: Confirm = False
    ) -> DeletedResult:
        """Remove a task watcher (requires confirm=true)."""
        return do_remove_task_watcher(runtime.get_client(), task_id, user_id, confirm)


def _register_create_task_relation() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_SAFE)
    def create_task_relation(
        task_id: TaskId, related_task_id: TaskId, relation: RelationKind
    ) -> dict[str, Any]:
        """Link two tasks (blocks or related; returns resolved relation)."""
        return do_create_task_relation(runtime.get_client(), task_id, related_task_id, relation)


def _register_delete_task_relation() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def delete_task_relation(
        task_id: TaskId, relation_id: RelationId, confirm: Confirm = False
    ) -> DeletedResult:
        """Remove a task relation (requires confirm=true)."""
        return do_delete_task_relation(runtime.get_client(), task_id, relation_id, confirm)


def _register_delete_attachment() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def delete_attachment(attachment_id: AttachmentId, confirm: Confirm = False) -> DeletedResult:
        """Delete attachment metadata/row only (requires confirm=true)."""
        return do_delete_attachment(runtime.get_client(), attachment_id, confirm)


_WRITE_REGISTRARS = (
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
    _register_create_task_relation,
    _register_delete_task_relation,
    _register_delete_attachment,
)


def register_writes() -> None:
    """Register this domain's write tools (idempotency is handled centrally)."""
    for register in _WRITE_REGISTRARS:
        register()


__all__ = [
    "RelationKind",
    "TaskPriority",
    "do_add_task_tag",
    "do_add_task_watcher",
    "do_create_task",
    "do_create_task_relation",
    "do_delete_attachment",
    "do_delete_task",
    "do_delete_task_relation",
    "do_duplicate_task",
    "do_get_task",
    "do_get_task_by_key",
    "do_list_project_activity",
    "do_list_tags",
    "do_list_task_activity",
    "do_list_task_attachments",
    "do_list_tasks",
    "do_move_task",
    "do_remove_task_tag",
    "do_remove_task_watcher",
    "do_restore_task",
    "do_update_task",
    "get_task",
    "get_task_by_key",
    "list_project_activity",
    "list_tags",
    "list_task_activity",
    "list_task_attachments",
    "list_tasks",
    "register_writes",
]
