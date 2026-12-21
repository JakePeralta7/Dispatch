"""Template tools: project and task template libraries plus instantiation.

A project template is a workspace-scoped snapshot of a project; instantiating
it creates a new project with shifted dates and resolved assignees. A task
template is a reusable task definition applied inside one project.

Every tool follows the Dispatch MCP surface conventions: honest annotations,
strict schemas and fenced output from runtime.tool, idempotency keys on
creates (the instantiate endpoints forward the key to the API), expected
updated_at on updates, and dry-run/plan-token gates on destructive deletes.
"""

from __future__ import annotations

from typing import Any, Literal, NotRequired, TypedDict

from dispatch_mcp import idempotency, runtime, safety
from dispatch_mcp.client import DispatchClient
from dispatch_mcp.helpers._shared import (
    all_rows,
    check_updated_at,
    deleted,
    destructive_gate,
    one,
    paged_all,
    require_mutable,
    write,
)
from dispatch_mcp.results import DeletedResult, ListResult
from dispatch_mcp.schema import (
    AssigneePolicy,
    Confirm,
    DateString,
    DestructiveDryRun,
    Detail,
    ExpectedUpdatedAt,
    IdempotencyKey,
    Limit,
    Page,
    PlanToken,
    ProjectId,
    TemplateId,
    WorkspaceId,
)

TaskPriority = Literal["none", "low", "medium", "high", "urgent"]


class TemplateSubtaskInput(TypedDict):
    """One subtask definition stored on a task template."""

    title: str
    priority: NotRequired[TaskPriority]
    description_json: NotRequired[dict[str, Any] | None]
    estimate: NotRequired[int | None]


def _find_project_template(
    client: DispatchClient, workspace_id: int, template_id: int
) -> dict[str, Any]:
    rows = all_rows(
        client,
        "GET",
        f"/workspaces/{workspace_id}/project-templates",
        params={"include_archived": True},
    )
    row = next((item for item in rows if item.get("id") == template_id), None)
    if row is None:
        raise runtime.DispatchMcpError(
            "NOT_FOUND", f"project template {template_id} not found in workspace {workspace_id}"
        )
    return row


def _find_task_template(
    client: DispatchClient, workspace_id: int, template_id: int
) -> dict[str, Any]:
    rows = all_rows(
        client,
        "GET",
        f"/workspaces/{workspace_id}/task-templates",
        params={"include_archived": True},
    )
    row = next((item for item in rows if item.get("id") == template_id), None)
    if row is None:
        raise runtime.DispatchMcpError(
            "NOT_FOUND", f"task template {template_id} not found in workspace {workspace_id}"
        )
    return row


# --- project-template reads --------------------------------------------------


@runtime.dispatch_errors
def do_list_project_templates(
    client: DispatchClient,
    workspace_id: int,
    include_archived: bool = False,
    page: int = 1,
    limit: int = 20,
) -> ListResult:
    params = {"include_archived": True} if include_archived else None
    return paged_all(
        client,
        "GET",
        f"/workspaces/{workspace_id}/project-templates",
        params=params,
        page=page,
        limit=limit,
    )


@runtime.dispatch_errors
def do_get_project_template(
    client: DispatchClient, workspace_id: int, template_id: int
) -> dict[str, Any]:
    return one(client, "GET", f"/workspaces/{workspace_id}/project-templates/{template_id}")


# --- task-template reads -----------------------------------------------------


@runtime.dispatch_errors
def do_list_task_templates(
    client: DispatchClient,
    workspace_id: int,
    include_archived: bool = False,
    page: int = 1,
    limit: int = 20,
) -> ListResult:
    params = {"include_archived": True} if include_archived else None
    return paged_all(
        client,
        "GET",
        f"/workspaces/{workspace_id}/task-templates",
        params=params,
        page=page,
        limit=limit,
    )


@runtime.dispatch_errors
def do_get_task_template(
    client: DispatchClient, workspace_id: int, template_id: int
) -> dict[str, Any]:
    return one(client, "GET", f"/workspaces/{workspace_id}/task-templates/{template_id}")


@runtime.tool(annotations=runtime.READ_ONLY)
def list_project_templates(
    workspace_id: WorkspaceId,
    include_archived: bool = False,
    page: Page = 1,
    limit: Limit = 20,
    *,
    detail: Detail = "detailed",
) -> ListResult:
    """List workspace project templates (paginated). Not task templates; list_task_templates."""
    return do_list_project_templates(
        runtime.get_client(), workspace_id, include_archived, page, limit
    )


@runtime.tool(annotations=runtime.READ_ONLY)
def get_project_template(
    workspace_id: WorkspaceId,
    template_id: TemplateId,
    *,
    detail: Detail = "detailed",
) -> dict[str, Any]:
    """Get one project template with snapshot. Not task templates; use get_task_template."""
    return do_get_project_template(runtime.get_client(), workspace_id, template_id)


@runtime.tool(annotations=runtime.READ_ONLY)
def list_task_templates(
    workspace_id: WorkspaceId,
    include_archived: bool = False,
    page: Page = 1,
    limit: Limit = 20,
    *,
    detail: Detail = "detailed",
) -> ListResult:
    """List workspace task templates (paginated). Not project templates; list_project_templates."""
    return do_list_task_templates(runtime.get_client(), workspace_id, include_archived, page, limit)


@runtime.tool(annotations=runtime.READ_ONLY)
def get_task_template(
    workspace_id: WorkspaceId,
    template_id: TemplateId,
    *,
    detail: Detail = "detailed",
) -> dict[str, Any]:
    """Get one task template definition. Not project templates; use get_project_template."""
    return do_get_task_template(runtime.get_client(), workspace_id, template_id)


# --- project-template writes -------------------------------------------------


@runtime.dispatch_errors
def do_create_project_template(
    client: DispatchClient,
    workspace_id: int,
    project_id: int,
    name: str,
    description: str | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {"project_id": project_id, "name": name}
    if description is not None:
        body["description"] = description
    return idempotency.run(
        "create_project_template",
        idempotency_key,
        # The fingerprint is the exact request (scope + body): any changed
        # argument must be a 422 idempotency_key_reused, never a silent replay.
        {"workspace_id": workspace_id, **body},
        lambda: write(client, "POST", f"/workspaces/{workspace_id}/project-templates", json=body),
    )


@runtime.dispatch_errors
def do_update_project_template(
    client: DispatchClient,
    workspace_id: int,
    template_id: int,
    name: str | None = None,
    description: str | None = None,
    clear_description: bool = False,
    is_archived: bool | None = None,
    expected_updated_at: str | None = None,
) -> dict[str, Any]:
    if clear_description and description is not None:
        raise runtime.DispatchMcpError(
            "INVALID_INPUT", "Pass description or clear_description, not both."
        )
    require_mutable(
        "update_project_template",
        name=name,
        description=description,
        clear_description=True if clear_description else None,
        is_archived=is_archived,
    )
    if expected_updated_at is not None:
        check_updated_at(
            _find_project_template(client, workspace_id, template_id),
            expected_updated_at,
            "project template",
        )
    body: dict[str, Any] = {}
    if name is not None:
        body["name"] = name
    if clear_description:
        body["description"] = None
    elif description is not None:
        body["description"] = description
    if is_archived is not None:
        body["is_archived"] = is_archived
    return write(
        client,
        "PATCH",
        f"/workspaces/{workspace_id}/project-templates/{template_id}",
        json=body,
    )


def _delete_project_template_plan(
    client: DispatchClient, workspace_id: int, template_id: int
) -> safety.Plan:
    row = _find_project_template(client, workspace_id, template_id)
    return safety.Plan(
        tool="delete_project_template",
        action="delete project template",
        arguments={"workspace_id": workspace_id, "template_id": template_id},
        target={
            "workspace_id": workspace_id,
            **{
                key: row[key]
                for key in (
                    "id",
                    "name",
                    "task_count",
                    "subtask_count",
                    "field_count",
                    "is_archived",
                    "updated_at",
                )
                if row.get(key) is not None
            },
        },
        note="Projects already created from this template are not affected.",
    )


@runtime.dispatch_errors
def do_delete_project_template(
    client: DispatchClient,
    workspace_id: int,
    template_id: int,
    confirm: bool = False,
    dry_run: bool = False,
    plan_token: str | None = None,
) -> DeletedResult:
    gate = destructive_gate(
        "delete_project_template",
        confirm=confirm,
        dry_run=dry_run,
        plan_token=plan_token,
        plan=lambda: _delete_project_template_plan(client, workspace_id, template_id),
    )
    if gate is not None:
        return gate
    return deleted(client, "DELETE", f"/workspaces/{workspace_id}/project-templates/{template_id}")


@runtime.dispatch_errors
def do_instantiate_project_template(
    client: DispatchClient,
    workspace_id: int,
    template_id: int,
    name: str | None = None,
    start_date: str | None = None,
    owner_id: int | None = None,
    skip_weekends: bool = False,
    assignee_policy: AssigneePolicy = "drop",
    key_prefix: str | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "skip_weekends": skip_weekends,
        "assignee_policy": assignee_policy,
    }
    if name is not None:
        body["name"] = name
    if start_date is not None:
        body["start_date"] = start_date
    if owner_id is not None:
        body["owner_id"] = owner_id
    if key_prefix is not None:
        body["key_prefix"] = key_prefix
    return write(
        client,
        "POST",
        f"/workspaces/{workspace_id}/project-templates/{template_id}/instantiate",
        json=body,
        idempotency_key=idempotency_key,
    )


# --- task-template writes ----------------------------------------------------


@runtime.dispatch_errors
def do_create_task_template(
    client: DispatchClient,
    workspace_id: int,
    name: str,
    title: str,
    description: str | None = None,
    description_json: dict[str, Any] | None = None,
    priority: TaskPriority = "none",
    estimate: int | None = None,
    status_name: str | None = None,
    custom_fields: dict[str, Any] | None = None,
    tag_names: list[str] | None = None,
    subtasks: list[TemplateSubtaskInput] | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {"name": name, "title": title, "priority": priority}
    if description is not None:
        body["description"] = description
    if description_json is not None:
        body["description_json"] = description_json
    if estimate is not None:
        body["estimate"] = estimate
    if status_name is not None:
        body["status_name"] = status_name
    if custom_fields is not None:
        body["custom_fields"] = custom_fields
    if tag_names is not None:
        body["tag_names"] = tag_names
    if subtasks is not None:
        body["subtasks"] = subtasks
    return idempotency.run(
        "create_task_template",
        idempotency_key,
        {"workspace_id": workspace_id, **body},
        lambda: write(client, "POST", f"/workspaces/{workspace_id}/task-templates", json=body),
    )


@runtime.dispatch_errors
def do_update_task_template(
    client: DispatchClient,
    workspace_id: int,
    template_id: int,
    name: str | None = None,
    title: str | None = None,
    description: str | None = None,
    clear_description: bool = False,
    description_json: dict[str, Any] | None = None,
    priority: TaskPriority | None = None,
    estimate: int | None = None,
    status_name: str | None = None,
    custom_fields: dict[str, Any] | None = None,
    tag_names: list[str] | None = None,
    subtasks: list[TemplateSubtaskInput] | None = None,
    is_archived: bool | None = None,
    expected_updated_at: str | None = None,
) -> dict[str, Any]:
    if clear_description and description is not None:
        raise runtime.DispatchMcpError(
            "INVALID_INPUT", "Pass description or clear_description, not both."
        )
    require_mutable(
        "update_task_template",
        name=name,
        title=title,
        description=description,
        clear_description=True if clear_description else None,
        description_json=description_json,
        priority=priority,
        estimate=estimate,
        status_name=status_name,
        custom_fields=custom_fields,
        tag_names=tag_names,
        subtasks=subtasks,
        is_archived=is_archived,
    )
    if expected_updated_at is not None:
        check_updated_at(
            _find_task_template(client, workspace_id, template_id),
            expected_updated_at,
            "task template",
        )
    body: dict[str, Any] = {}
    if name is not None:
        body["name"] = name
    if title is not None:
        body["title"] = title
    if clear_description:
        body["description"] = None
    elif description is not None:
        body["description"] = description
    if description_json is not None:
        body["description_json"] = description_json
    if priority is not None:
        body["priority"] = priority
    if estimate is not None:
        body["estimate"] = estimate
    if status_name is not None:
        body["status_name"] = status_name
    if custom_fields is not None:
        body["custom_fields"] = custom_fields
    if tag_names is not None:
        body["tag_names"] = tag_names
    if subtasks is not None:
        body["subtasks"] = subtasks
    if is_archived is not None:
        body["is_archived"] = is_archived
    return write(
        client,
        "PATCH",
        f"/workspaces/{workspace_id}/task-templates/{template_id}",
        json=body,
    )


def _delete_task_template_plan(
    client: DispatchClient, workspace_id: int, template_id: int
) -> safety.Plan:
    row = _find_task_template(client, workspace_id, template_id)
    return safety.Plan(
        tool="delete_task_template",
        action="delete task template",
        arguments={"workspace_id": workspace_id, "template_id": template_id},
        target={
            "workspace_id": workspace_id,
            **{
                key: row[key]
                for key in ("id", "name", "title", "priority", "is_archived", "updated_at")
                if row.get(key) is not None
            },
        },
        note="Tasks already created from this template are not affected.",
    )


@runtime.dispatch_errors
def do_delete_task_template(
    client: DispatchClient,
    workspace_id: int,
    template_id: int,
    confirm: bool = False,
    dry_run: bool = False,
    plan_token: str | None = None,
) -> DeletedResult:
    gate = destructive_gate(
        "delete_task_template",
        confirm=confirm,
        dry_run=dry_run,
        plan_token=plan_token,
        plan=lambda: _delete_task_template_plan(client, workspace_id, template_id),
    )
    if gate is not None:
        return gate
    return deleted(client, "DELETE", f"/workspaces/{workspace_id}/task-templates/{template_id}")


@runtime.dispatch_errors
def do_instantiate_task_template(
    client: DispatchClient,
    project_id: int,
    template_id: int,
    title: str | None = None,
    status_id: int | None = None,
    board_id: int | None = None,
    assignee_id: int | None = None,
    parent_task_id: int | None = None,
    start_date: str | None = None,
    due_date: str | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {}
    if title is not None:
        body["title"] = title
    if status_id is not None:
        body["status_id"] = status_id
    if board_id is not None:
        body["board_id"] = board_id
    if assignee_id is not None:
        body["assignee_id"] = assignee_id
    if parent_task_id is not None:
        body["parent_task_id"] = parent_task_id
    if start_date is not None:
        body["start_date"] = start_date
    if due_date is not None:
        body["due_date"] = due_date
    return write(
        client,
        "POST",
        f"/projects/{project_id}/task-templates/{template_id}/instantiate",
        json=body,
        idempotency_key=idempotency_key,
    )


# --- write registration ------------------------------------------------------


def _register_create_project_template() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def create_project_template(
        workspace_id: WorkspaceId,
        project_id: ProjectId,
        name: str,
        description: str | None = None,
        idempotency_key: IdempotencyKey = None,
    ) -> dict[str, Any]:
        """Snapshot a project into a workspace template (returns summary)."""
        return do_create_project_template(
            runtime.get_client(), workspace_id, project_id, name, description, idempotency_key
        )


def _register_update_project_template() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def update_project_template(
        workspace_id: WorkspaceId,
        template_id: TemplateId,
        name: str | None = None,
        description: str | None = None,
        clear_description: bool = False,
        is_archived: bool | None = None,
        expected_updated_at: ExpectedUpdatedAt = None,
    ) -> dict[str, Any]:
        """Rename/describe/archive a project template (>=1 field); omitted unchanged."""
        return do_update_project_template(
            runtime.get_client(),
            workspace_id,
            template_id,
            name,
            description,
            clear_description,
            is_archived,
            expected_updated_at,
        )


def _register_delete_project_template() -> None:
    @runtime.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def delete_project_template(
        workspace_id: WorkspaceId,
        template_id: TemplateId,
        confirm: Confirm = False,
        dry_run: DestructiveDryRun = False,
        plan_token: PlanToken = None,
    ) -> DeletedResult:
        """Delete a project template; dry_run previews, confirm=true applies."""
        return do_delete_project_template(
            runtime.get_client(), workspace_id, template_id, confirm, dry_run, plan_token
        )


def _register_instantiate_project_template() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def instantiate_project_template(
        workspace_id: WorkspaceId,
        template_id: TemplateId,
        name: str | None = None,
        start_date: DateString | None = None,
        owner_id: int | None = None,
        skip_weekends: bool = False,
        assignee_policy: AssigneePolicy = "drop",
        key_prefix: str | None = None,
        idempotency_key: IdempotencyKey = None,
    ) -> dict[str, Any]:
        """Create a project from a template with shifted dates and resolved assignees."""
        return do_instantiate_project_template(
            runtime.get_client(),
            workspace_id,
            template_id,
            name,
            start_date,
            owner_id,
            skip_weekends,
            assignee_policy,
            key_prefix,
            idempotency_key,
        )


def _register_create_task_template() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def create_task_template(
        workspace_id: WorkspaceId,
        name: str,
        title: str,
        description: str | None = None,
        description_json: dict[str, Any] | None = None,
        priority: TaskPriority = "none",
        estimate: int | None = None,
        status_name: str | None = None,
        custom_fields: dict[str, Any] | None = None,
        tag_names: list[str] | None = None,
        subtasks: list[TemplateSubtaskInput] | None = None,
        idempotency_key: IdempotencyKey = None,
    ) -> dict[str, Any]:
        """Create a reusable task definition (returns the template)."""
        return do_create_task_template(
            runtime.get_client(),
            workspace_id,
            name,
            title,
            description,
            description_json,
            priority,
            estimate,
            status_name,
            custom_fields,
            tag_names,
            subtasks,
            idempotency_key,
        )


def _register_update_task_template() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def update_task_template(
        workspace_id: WorkspaceId,
        template_id: TemplateId,
        name: str | None = None,
        title: str | None = None,
        description: str | None = None,
        clear_description: bool = False,
        description_json: dict[str, Any] | None = None,
        priority: TaskPriority | None = None,
        estimate: int | None = None,
        status_name: str | None = None,
        custom_fields: dict[str, Any] | None = None,
        tag_names: list[str] | None = None,
        subtasks: list[TemplateSubtaskInput] | None = None,
        is_archived: bool | None = None,
        expected_updated_at: ExpectedUpdatedAt = None,
    ) -> dict[str, Any]:
        """Edit a task template (>=1 field); omitted fields are unchanged."""
        return do_update_task_template(
            runtime.get_client(),
            workspace_id,
            template_id,
            name,
            title,
            description,
            clear_description,
            description_json,
            priority,
            estimate,
            status_name,
            custom_fields,
            tag_names,
            subtasks,
            is_archived,
            expected_updated_at,
        )


def _register_delete_task_template() -> None:
    @runtime.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def delete_task_template(
        workspace_id: WorkspaceId,
        template_id: TemplateId,
        confirm: Confirm = False,
        dry_run: DestructiveDryRun = False,
        plan_token: PlanToken = None,
    ) -> DeletedResult:
        """Delete a task template; dry_run previews, confirm=true applies."""
        return do_delete_task_template(
            runtime.get_client(), workspace_id, template_id, confirm, dry_run, plan_token
        )


def _register_instantiate_task_template() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def instantiate_task_template(
        project_id: ProjectId,
        template_id: TemplateId,
        title: str | None = None,
        status_id: int | None = None,
        board_id: int | None = None,
        assignee_id: int | None = None,
        parent_task_id: int | None = None,
        start_date: DateString | None = None,
        due_date: DateString | None = None,
        idempotency_key: IdempotencyKey = None,
    ) -> dict[str, Any]:
        """Create a task and its subtasks from a task template (returns the task)."""
        return do_instantiate_task_template(
            runtime.get_client(),
            project_id,
            template_id,
            title,
            status_id,
            board_id,
            assignee_id,
            parent_task_id,
            start_date,
            due_date,
            idempotency_key,
        )


_WRITE_REGISTRARS = (
    _register_create_project_template,
    _register_update_project_template,
    _register_delete_project_template,
    _register_instantiate_project_template,
    _register_create_task_template,
    _register_update_task_template,
    _register_delete_task_template,
    _register_instantiate_task_template,
)


def register_writes() -> None:
    """Register this domain's write tools (idempotency is handled centrally)."""
    for register in _WRITE_REGISTRARS:
        register()


__all__ = [
    "TemplateSubtaskInput",
    "do_create_project_template",
    "do_create_task_template",
    "do_delete_project_template",
    "do_delete_task_template",
    "do_get_project_template",
    "do_get_task_template",
    "do_instantiate_project_template",
    "do_instantiate_task_template",
    "do_list_project_templates",
    "do_list_task_templates",
    "do_update_project_template",
    "do_update_task_template",
    "get_project_template",
    "get_task_template",
    "list_project_templates",
    "list_task_templates",
    "register_writes",
]
