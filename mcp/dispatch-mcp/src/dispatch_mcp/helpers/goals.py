"""Goal/OKR, portfolio and strategy-map tools (E22).

Reads are always available; writes register only outside read-only mode.
Rollups are computed by the Dispatch API under project-private visibility, so
a hidden linked project/task never leaks through a goal or portfolio result.
Names, titles and descriptions are fenced by the tool wrapper like every
other Dispatch text field; goal/portfolio create and update carry the usual
strict-input, idempotency, expected_updated_at and destructive dry-run gates.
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
    paged_all,
    require_mutable,
    write,
)
from dispatch_mcp.results import DeletedResult, ListResult
from dispatch_mcp.schema import (
    Confirm,
    DestructiveDryRun,
    Detail,
    ExpectedUpdatedAt,
    GoalId,
    IdempotencyKey,
    Limit,
    Page,
    PlanToken,
    PortfolioId,
    ProjectId,
    TaskId,
    UserId,
    WorkspaceId,
)

GoalKind = Literal["objective", "key_result"]
GoalStatus = Literal["not_started", "on_track", "at_risk", "off_track", "completed", "cancelled"]
GoalProgressMode = Literal["manual", "projects", "tasks"]

TitleArg = Annotated[
    str, Field(description="Goal title (1-150 chars).", min_length=1, max_length=150)
]
PortfolioNameArg = Annotated[
    str, Field(description="Portfolio name (1-100 chars).", min_length=1, max_length=100)
]
DescriptionArg = Annotated[
    str | None, Field(description="Optional description (up to 2000 chars).", max_length=2000)
]
OwnerArg = Annotated[
    UserId | None, Field(description="Goal/portfolio owner id (a workspace member); omit for self.")
]
ParentArg = Annotated[
    GoalId | None, Field(description="Parent objective id (key_result goals only).")
]
ProgressArg = Annotated[int, Field(description="Manual progress percentage (0-100).", ge=0, le=100)]
ProgressPatchArg = Annotated[
    int | None, Field(description="Manual progress percentage (0-100).", ge=0, le=100)
]
ClearFlagArg = Annotated[
    bool,
    Field(description="Explicitly clear this nullable field (send null in the PATCH)."),
]
VersionArg = Annotated[
    int | None, Field(description="Expected version; a stale value fails with CONFLICT.", ge=1)
]
GoalProjectIdsArg = Annotated[
    list[ProjectId] | None,
    Field(description="Visible project ids to link on create (max 50).", max_length=50),
]
GoalTaskIdsArg = Annotated[
    list[TaskId] | None,
    Field(description="Visible task ids to link on create (max 200).", max_length=200),
]
PortfolioProjectIdsArg = Annotated[
    list[ProjectId] | None,
    Field(description="Visible project ids to link on create (max 100).", max_length=100),
]
GoalStatusFilter = Annotated[
    GoalStatus | None,
    Field(description="Filter by goal status; omit for every status."),
]
GoalKindFilter = Annotated[
    GoalKind | None,
    Field(description="Filter by goal kind; omit for both."),
]
OwnerFilter = Annotated[
    UserId | None, Field(description="Filter by owner user id; omit for every owner.")
]
ParentFilter = Annotated[
    GoalId | None, Field(description="Filter key results by parent objective id.")
]


def _goal_identity(goal: dict[str, Any]) -> dict[str, Any]:
    keys = (
        "id",
        "workspace_id",
        "title",
        "kind",
        "parent_goal_id",
        "owner_id",
        "status",
        "progress_mode",
        "progress",
        "version",
        "updated_at",
        "linked_project_count",
        "linked_task_count",
    )
    return {key: goal[key] for key in keys if goal.get(key) is not None}


def _portfolio_identity(portfolio: dict[str, Any]) -> dict[str, Any]:
    keys = (
        "id",
        "workspace_id",
        "name",
        "owner_id",
        "health",
        "project_count",
        "version",
        "updated_at",
    )
    return {key: portfolio[key] for key in keys if portfolio.get(key) is not None}


# --- reads ---------------------------------------------------------------------


@runtime.dispatch_errors
def do_list_goals(
    client: DispatchClient,
    workspace_id: int,
    *,
    kind: str | None = None,
    status: str | None = None,
    owner_id: int | None = None,
    parent_goal_id: int | None = None,
    page: int = 1,
    limit: int = 50,
) -> ListResult:
    params: dict[str, Any] = {}
    if kind is not None:
        params["kind"] = kind
    if status is not None:
        params["status"] = status
    if owner_id is not None:
        params["owner_id"] = owner_id
    if parent_goal_id is not None:
        params["parent_goal_id"] = parent_goal_id
    return paged_all(
        client,
        "GET",
        f"/workspaces/{workspace_id}/goals",
        params=params,
        page=page,
        limit=limit,
    )


@runtime.dispatch_errors
def do_get_goal(client: DispatchClient, goal_id: int) -> dict[str, Any]:
    return one(client, "GET", f"/goals/{goal_id}")


@runtime.dispatch_errors
def do_get_strategy_map(client: DispatchClient, workspace_id: int) -> dict[str, Any]:
    return one(client, "GET", f"/workspaces/{workspace_id}/strategy-map")


@runtime.dispatch_errors
def do_list_portfolios(
    client: DispatchClient, workspace_id: int, page: int = 1, limit: int = 50
) -> ListResult:
    return paged_all(
        client,
        "GET",
        f"/workspaces/{workspace_id}/portfolios",
        page=page,
        limit=limit,
    )


@runtime.dispatch_errors
def do_get_portfolio(client: DispatchClient, portfolio_id: int) -> dict[str, Any]:
    return one(client, "GET", f"/portfolios/{portfolio_id}")


@runtime.tool(annotations=runtime.READ_ONLY)
def list_goals(
    workspace_id: WorkspaceId,
    kind: GoalKindFilter = None,
    status: GoalStatusFilter = None,
    owner_id: OwnerFilter = None,
    parent_goal_id: ParentFilter = None,
    page: Page = 1,
    limit: Limit = 50,
    *,
    detail: Detail = "detailed",
) -> ListResult:
    """List workspace goals/OKRs with optional kind/status/owner/parent filters."""
    return do_list_goals(
        runtime.get_client(),
        workspace_id,
        kind=kind,
        status=status,
        owner_id=owner_id,
        parent_goal_id=parent_goal_id,
        page=page,
        limit=limit,
    )


@runtime.tool(annotations=runtime.READ_ONLY)
def get_goal(goal_id: GoalId, *, detail: Detail = "detailed") -> dict[str, Any]:
    """Get one goal with its visible linked projects and tasks."""
    return do_get_goal(runtime.get_client(), goal_id)


@runtime.tool(annotations=runtime.READ_ONLY)
def get_strategy_map(workspace_id: WorkspaceId, *, detail: Detail = "detailed") -> dict[str, Any]:
    """Workspace strategy map: goal summaries plus portfolio health rollups."""
    return do_get_strategy_map(runtime.get_client(), workspace_id)


@runtime.tool(annotations=runtime.READ_ONLY)
def list_portfolios(
    workspace_id: WorkspaceId,
    page: Page = 1,
    limit: Limit = 50,
    *,
    detail: Detail = "detailed",
) -> ListResult:
    """List workspace portfolios with health rollups."""
    return do_list_portfolios(runtime.get_client(), workspace_id, page, limit)


@runtime.tool(annotations=runtime.READ_ONLY)
def get_portfolio(portfolio_id: PortfolioId, *, detail: Detail = "detailed") -> dict[str, Any]:
    """Get one portfolio with its visible project health rows."""
    return do_get_portfolio(runtime.get_client(), portfolio_id)


# --- goal writes ---------------------------------------------------------------


@runtime.dispatch_errors
def do_create_goal(
    client: DispatchClient,
    workspace_id: int,
    title: str,
    *,
    description: str | None = None,
    kind: str = "objective",
    parent_goal_id: int | None = None,
    owner_id: int | None = None,
    status: str = "not_started",
    progress_mode: str = "manual",
    progress: int = 0,
    project_ids: list[int] | None = None,
    task_ids: list[int] | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    def call() -> dict[str, Any]:
        body: dict[str, Any] = {
            "title": title,
            "kind": kind,
            "status": status,
            "progress_mode": progress_mode,
            "progress": progress,
        }
        if description is not None:
            body["description"] = description
        if parent_goal_id is not None:
            body["parent_goal_id"] = parent_goal_id
        if owner_id is not None:
            body["owner_id"] = owner_id
        if project_ids is not None:
            body["project_ids"] = project_ids
        if task_ids is not None:
            body["task_ids"] = task_ids
        return write(client, "POST", f"/workspaces/{workspace_id}/goals", json=body)

    return idempotency.run(
        "create_goal",
        idempotency_key,
        {
            "workspace_id": workspace_id,
            "title": title,
            "description": description,
            "kind": kind,
            "parent_goal_id": parent_goal_id,
            "owner_id": owner_id,
            "status": status,
            "progress_mode": progress_mode,
            "progress": progress,
            "project_ids": project_ids,
            "task_ids": task_ids,
        },
        call,
    )


@runtime.dispatch_errors
def do_update_goal(
    client: DispatchClient,
    goal_id: int,
    *,
    title: str | None = None,
    description: str | None = None,
    clear_description: bool = False,
    kind: str | None = None,
    parent_goal_id: int | None = None,
    clear_parent_goal_id: bool = False,
    owner_id: int | None = None,
    status: str | None = None,
    progress_mode: str | None = None,
    progress: int | None = None,
    version: int | None = None,
    expected_updated_at: str | None = None,
) -> dict[str, Any]:
    if clear_description and description is not None:
        raise runtime.DispatchMcpError(
            "INVALID_INPUT", "Pass description or clear_description, not both."
        )
    if clear_parent_goal_id and parent_goal_id is not None:
        raise runtime.DispatchMcpError(
            "INVALID_INPUT",
            "Pass parent_goal_id or clear_parent_goal_id, not both.",
        )
    if kind == "objective" and parent_goal_id is not None:
        raise runtime.DispatchMcpError(
            "INVALID_INPUT", "An objective cannot have a parent_goal_id."
        )
    require_mutable(
        "update_goal",
        title=title,
        description=description,
        clear_description=True if clear_description else None,
        kind=kind,
        parent_goal_id=parent_goal_id,
        clear_parent_goal_id=True if clear_parent_goal_id else None,
        owner_id=owner_id,
        status=status,
        progress_mode=progress_mode,
        progress=progress,
    )
    if expected_updated_at is not None:
        check_updated_at(one(client, "GET", f"/goals/{goal_id}"), expected_updated_at, "goal")
    body: dict[str, Any] = {
        key: value
        for key, value in (
            ("title", title),
            ("description", description),
            ("kind", kind),
            ("parent_goal_id", parent_goal_id),
            ("owner_id", owner_id),
            ("status", status),
            ("progress_mode", progress_mode),
            ("progress", progress),
            ("version", version),
        )
        if value is not None
    }
    if clear_description:
        body["description"] = None
    # Transitioning a key result to an objective must clear its parent in the
    # same PATCH or the API rejects the resulting objective-with-parent state.
    if clear_parent_goal_id or kind == "objective":
        body["parent_goal_id"] = None
    return write(client, "PATCH", f"/goals/{goal_id}", json=body)


def _unlink_goal_project_plan(client: DispatchClient, goal_id: int, project_id: int) -> safety.Plan:
    goal = one(client, "GET", f"/goals/{goal_id}")
    projects = goal.get("linked_projects")
    linked = next(
        (
            item
            for item in (projects if isinstance(projects, list) else [])
            if isinstance(item, dict) and item.get("id") == project_id
        ),
        None,
    )
    return safety.Plan(
        tool="unlink_goal_project",
        action="unlink project from goal",
        arguments={"goal_id": goal_id, "project_id": project_id},
        target={
            "goal": _goal_identity(goal),
            "project_id": project_id,
            "linked_project": (
                {
                    "id": linked.get("id"),
                    "name": linked.get("name"),
                    "key_prefix": linked.get("key_prefix"),
                }
                if linked is not None
                else None
            ),
        },
        affected_count=1 if linked is not None else 0,
        note="Idempotent in the Dispatch API: an already-absent link is a no-op.",
    )


@runtime.dispatch_errors
def do_unlink_goal_project(
    client: DispatchClient,
    goal_id: int,
    project_id: int,
    confirm: bool = False,
    dry_run: bool = False,
    plan_token: str | None = None,
) -> DeletedResult:
    gate = destructive_gate(
        "unlink_goal_project",
        confirm=confirm,
        dry_run=dry_run,
        plan_token=plan_token,
        plan=lambda: _unlink_goal_project_plan(client, goal_id, project_id),
    )
    if gate is not None:
        return gate
    return deleted(client, "DELETE", f"/goals/{goal_id}/projects/{project_id}")


def _unlink_goal_task_plan(client: DispatchClient, goal_id: int, task_id: int) -> safety.Plan:
    goal = one(client, "GET", f"/goals/{goal_id}")
    tasks = goal.get("linked_tasks")
    linked = next(
        (
            item
            for item in (tasks if isinstance(tasks, list) else [])
            if isinstance(item, dict) and item.get("id") == task_id
        ),
        None,
    )
    return safety.Plan(
        tool="unlink_goal_task",
        action="unlink task from goal",
        arguments={"goal_id": goal_id, "task_id": task_id},
        target={
            "goal": _goal_identity(goal),
            "task_id": task_id,
            "linked_task": (
                {
                    "id": linked.get("id"),
                    "key": linked.get("key"),
                    "title": linked.get("title"),
                }
                if linked is not None
                else None
            ),
        },
        affected_count=1 if linked is not None else 0,
        note="Idempotent in the Dispatch API: an already-absent link is a no-op.",
    )


@runtime.dispatch_errors
def do_unlink_goal_task(
    client: DispatchClient,
    goal_id: int,
    task_id: int,
    confirm: bool = False,
    dry_run: bool = False,
    plan_token: str | None = None,
) -> DeletedResult:
    gate = destructive_gate(
        "unlink_goal_task",
        confirm=confirm,
        dry_run=dry_run,
        plan_token=plan_token,
        plan=lambda: _unlink_goal_task_plan(client, goal_id, task_id),
    )
    if gate is not None:
        return gate
    return deleted(client, "DELETE", f"/goals/{goal_id}/tasks/{task_id}")


# --- portfolio writes ----------------------------------------------------------


@runtime.dispatch_errors
def do_create_portfolio(
    client: DispatchClient,
    workspace_id: int,
    name: str,
    *,
    description: str | None = None,
    owner_id: int | None = None,
    project_ids: list[int] | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    def call() -> dict[str, Any]:
        body: dict[str, Any] = {"name": name}
        if description is not None:
            body["description"] = description
        if owner_id is not None:
            body["owner_id"] = owner_id
        if project_ids is not None:
            body["project_ids"] = project_ids
        return write(client, "POST", f"/workspaces/{workspace_id}/portfolios", json=body)

    return idempotency.run(
        "create_portfolio",
        idempotency_key,
        {
            "workspace_id": workspace_id,
            "name": name,
            "description": description,
            "owner_id": owner_id,
            "project_ids": project_ids,
        },
        call,
    )


@runtime.dispatch_errors
def do_update_portfolio(
    client: DispatchClient,
    portfolio_id: int,
    *,
    name: str | None = None,
    description: str | None = None,
    clear_description: bool = False,
    owner_id: int | None = None,
    version: int | None = None,
    expected_updated_at: str | None = None,
) -> dict[str, Any]:
    if clear_description and description is not None:
        raise runtime.DispatchMcpError(
            "INVALID_INPUT", "Pass description or clear_description, not both."
        )
    require_mutable(
        "update_portfolio",
        name=name,
        description=description,
        clear_description=True if clear_description else None,
        owner_id=owner_id,
    )
    if expected_updated_at is not None:
        check_updated_at(
            one(client, "GET", f"/portfolios/{portfolio_id}"),
            expected_updated_at,
            "portfolio",
        )
    body: dict[str, Any] = {
        key: value
        for key, value in (
            ("name", name),
            ("description", description),
            ("owner_id", owner_id),
            ("version", version),
        )
        if value is not None
    }
    if clear_description:
        body["description"] = None
    return write(client, "PATCH", f"/portfolios/{portfolio_id}", json=body)


def _delete_goal_plan(client: DispatchClient, goal_id: int) -> safety.Plan:
    goal = one(client, "GET", f"/goals/{goal_id}")
    return safety.Plan(
        tool="delete_goal",
        action="delete goal and its links",
        arguments={"goal_id": goal_id},
        target=_goal_identity(goal),
    )


@runtime.dispatch_errors
def do_delete_goal(
    client: DispatchClient,
    goal_id: int,
    confirm: bool = False,
    dry_run: bool = False,
    plan_token: str | None = None,
) -> DeletedResult:
    gate = destructive_gate(
        "delete_goal",
        confirm=confirm,
        dry_run=dry_run,
        plan_token=plan_token,
        plan=lambda: _delete_goal_plan(client, goal_id),
    )
    if gate is not None:
        return gate
    return deleted(client, "DELETE", f"/goals/{goal_id}")


def _delete_portfolio_plan(client: DispatchClient, portfolio_id: int) -> safety.Plan:
    portfolio = one(client, "GET", f"/portfolios/{portfolio_id}")
    return safety.Plan(
        tool="delete_portfolio",
        action="delete portfolio and its project links",
        arguments={"portfolio_id": portfolio_id},
        target=_portfolio_identity(portfolio),
    )


@runtime.dispatch_errors
def do_delete_portfolio(
    client: DispatchClient,
    portfolio_id: int,
    confirm: bool = False,
    dry_run: bool = False,
    plan_token: str | None = None,
) -> DeletedResult:
    gate = destructive_gate(
        "delete_portfolio",
        confirm=confirm,
        dry_run=dry_run,
        plan_token=plan_token,
        plan=lambda: _delete_portfolio_plan(client, portfolio_id),
    )
    if gate is not None:
        return gate
    return deleted(client, "DELETE", f"/portfolios/{portfolio_id}")


def _unlink_portfolio_project_plan(
    client: DispatchClient, portfolio_id: int, project_id: int
) -> safety.Plan:
    portfolio = one(client, "GET", f"/portfolios/{portfolio_id}")
    projects = portfolio.get("projects")
    linked = next(
        (
            item
            for item in (projects if isinstance(projects, list) else [])
            if isinstance(item, dict) and item.get("id") == project_id
        ),
        None,
    )
    return safety.Plan(
        tool="unlink_portfolio_project",
        action="unlink project from portfolio",
        arguments={"portfolio_id": portfolio_id, "project_id": project_id},
        target={
            "portfolio": _portfolio_identity(portfolio),
            "project_id": project_id,
            "linked_project": (
                {
                    "id": linked.get("id"),
                    "name": linked.get("name"),
                    "key_prefix": linked.get("key_prefix"),
                }
                if linked is not None
                else None
            ),
        },
        affected_count=1 if linked is not None else 0,
        note="Idempotent in the Dispatch API: an already-absent link is a no-op.",
    )


@runtime.dispatch_errors
def do_unlink_portfolio_project(
    client: DispatchClient,
    portfolio_id: int,
    project_id: int,
    confirm: bool = False,
    dry_run: bool = False,
    plan_token: str | None = None,
) -> DeletedResult:
    gate = destructive_gate(
        "unlink_portfolio_project",
        confirm=confirm,
        dry_run=dry_run,
        plan_token=plan_token,
        plan=lambda: _unlink_portfolio_project_plan(client, portfolio_id, project_id),
    )
    if gate is not None:
        return gate
    return deleted(client, "DELETE", f"/portfolios/{portfolio_id}/projects/{project_id}")


# --- write registration --------------------------------------------------------


def _register_create_goal() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def create_goal(
        workspace_id: WorkspaceId,
        title: TitleArg,
        description: DescriptionArg = None,
        kind: GoalKind = "objective",
        parent_goal_id: ParentArg = None,
        owner_id: OwnerArg = None,
        status: GoalStatus = "not_started",
        progress_mode: GoalProgressMode = "manual",
        progress: ProgressArg = 0,
        project_ids: GoalProjectIdsArg = None,
        task_ids: GoalTaskIdsArg = None,
        idempotency_key: IdempotencyKey = None,
    ) -> dict[str, Any]:
        """Create an objective or key result (workspace member+)."""
        return do_create_goal(
            runtime.get_client(),
            workspace_id,
            title,
            description=description,
            kind=kind,
            parent_goal_id=parent_goal_id,
            owner_id=owner_id,
            status=status,
            progress_mode=progress_mode,
            progress=progress,
            project_ids=project_ids,
            task_ids=task_ids,
            idempotency_key=idempotency_key,
        )


def _register_update_goal() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def update_goal(
        goal_id: GoalId,
        title: TitleArg | None = None,
        description: DescriptionArg = None,
        clear_description: ClearFlagArg = False,
        kind: GoalKind | None = None,
        parent_goal_id: ParentArg = None,
        clear_parent_goal_id: ClearFlagArg = False,
        owner_id: OwnerArg = None,
        status: GoalStatus | None = None,
        progress_mode: GoalProgressMode | None = None,
        progress: ProgressPatchArg = None,
        version: VersionArg = None,
        expected_updated_at: ExpectedUpdatedAt = None,
    ) -> dict[str, Any]:
        """Update a goal (>=1 field); a stale version fails with CONFLICT."""
        return do_update_goal(
            runtime.get_client(),
            goal_id,
            title=title,
            description=description,
            clear_description=clear_description,
            kind=kind,
            parent_goal_id=parent_goal_id,
            clear_parent_goal_id=clear_parent_goal_id,
            owner_id=owner_id,
            status=status,
            progress_mode=progress_mode,
            progress=progress,
            version=version,
            expected_updated_at=expected_updated_at,
        )


def _register_delete_goal() -> None:
    @runtime.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def delete_goal(
        goal_id: GoalId,
        confirm: Confirm = False,
        dry_run: DestructiveDryRun = False,
        plan_token: PlanToken = None,
    ) -> DeletedResult:
        """Delete a goal; dry_run previews, confirm=true applies."""
        return do_delete_goal(runtime.get_client(), goal_id, confirm, dry_run, plan_token)


def _register_link_goal_project() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE_IDEMPOTENT)
    def link_goal_project(goal_id: GoalId, project_id: ProjectId) -> dict[str, Any]:
        """Link a visible project to a goal (idempotent; bumps goal version on change)."""
        return write(runtime.get_client(), "PUT", f"/goals/{goal_id}/projects/{project_id}")


def _register_unlink_goal_project() -> None:
    @runtime.tool(annotations=runtime.WRITE_DESTRUCTIVE_IDEMPOTENT)
    def unlink_goal_project(
        goal_id: GoalId,
        project_id: ProjectId,
        confirm: Confirm = False,
        dry_run: DestructiveDryRun = False,
        plan_token: PlanToken = None,
    ) -> DeletedResult:
        """Unlink a project from a goal; dry_run previews, confirm=true applies."""
        return do_unlink_goal_project(
            runtime.get_client(), goal_id, project_id, confirm, dry_run, plan_token
        )


def _register_link_goal_task() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE_IDEMPOTENT)
    def link_goal_task(goal_id: GoalId, task_id: TaskId) -> dict[str, Any]:
        """Link a visible task to a goal (idempotent; bumps goal version on change)."""
        return write(runtime.get_client(), "PUT", f"/goals/{goal_id}/tasks/{task_id}")


def _register_unlink_goal_task() -> None:
    @runtime.tool(annotations=runtime.WRITE_DESTRUCTIVE_IDEMPOTENT)
    def unlink_goal_task(
        goal_id: GoalId,
        task_id: TaskId,
        confirm: Confirm = False,
        dry_run: DestructiveDryRun = False,
        plan_token: PlanToken = None,
    ) -> DeletedResult:
        """Unlink a task from a goal; dry_run previews, confirm=true applies."""
        return do_unlink_goal_task(
            runtime.get_client(), goal_id, task_id, confirm, dry_run, plan_token
        )


def _register_create_portfolio() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def create_portfolio(
        workspace_id: WorkspaceId,
        name: PortfolioNameArg,
        description: DescriptionArg = None,
        owner_id: OwnerArg = None,
        project_ids: PortfolioProjectIdsArg = None,
        idempotency_key: IdempotencyKey = None,
    ) -> dict[str, Any]:
        """Create a portfolio of visible projects (workspace member+)."""
        return do_create_portfolio(
            runtime.get_client(),
            workspace_id,
            name,
            description=description,
            owner_id=owner_id,
            project_ids=project_ids,
            idempotency_key=idempotency_key,
        )


def _register_update_portfolio() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def update_portfolio(
        portfolio_id: PortfolioId,
        name: PortfolioNameArg | None = None,
        description: DescriptionArg = None,
        clear_description: ClearFlagArg = False,
        owner_id: OwnerArg = None,
        version: VersionArg = None,
        expected_updated_at: ExpectedUpdatedAt = None,
    ) -> dict[str, Any]:
        """Update a portfolio (>=1 field); a stale version fails with CONFLICT."""
        return do_update_portfolio(
            runtime.get_client(),
            portfolio_id,
            name=name,
            description=description,
            clear_description=clear_description,
            owner_id=owner_id,
            version=version,
            expected_updated_at=expected_updated_at,
        )


def _register_delete_portfolio() -> None:
    @runtime.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def delete_portfolio(
        portfolio_id: PortfolioId,
        confirm: Confirm = False,
        dry_run: DestructiveDryRun = False,
        plan_token: PlanToken = None,
    ) -> DeletedResult:
        """Delete a portfolio; dry_run previews, confirm=true applies."""
        return do_delete_portfolio(runtime.get_client(), portfolio_id, confirm, dry_run, plan_token)


def _register_link_portfolio_project() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE_IDEMPOTENT)
    def link_portfolio_project(portfolio_id: PortfolioId, project_id: ProjectId) -> dict[str, Any]:
        """Link a visible project to a portfolio (idempotent; bumps version on change)."""
        return write(
            runtime.get_client(),
            "PUT",
            f"/portfolios/{portfolio_id}/projects/{project_id}",
        )


def _register_unlink_portfolio_project() -> None:
    @runtime.tool(annotations=runtime.WRITE_DESTRUCTIVE_IDEMPOTENT)
    def unlink_portfolio_project(
        portfolio_id: PortfolioId,
        project_id: ProjectId,
        confirm: Confirm = False,
        dry_run: DestructiveDryRun = False,
        plan_token: PlanToken = None,
    ) -> DeletedResult:
        """Unlink a project from a portfolio; dry_run previews, confirm=true applies."""
        return do_unlink_portfolio_project(
            runtime.get_client(),
            portfolio_id,
            project_id,
            confirm,
            dry_run,
            plan_token,
        )


_WRITE_REGISTRARS = (
    _register_create_goal,
    _register_update_goal,
    _register_delete_goal,
    _register_link_goal_project,
    _register_unlink_goal_project,
    _register_link_goal_task,
    _register_unlink_goal_task,
    _register_create_portfolio,
    _register_update_portfolio,
    _register_delete_portfolio,
    _register_link_portfolio_project,
    _register_unlink_portfolio_project,
)


def register_writes() -> None:
    """Register this domain's write tools."""
    for register in _WRITE_REGISTRARS:
        register()


__all__ = [
    "do_create_goal",
    "do_create_portfolio",
    "do_delete_goal",
    "do_delete_portfolio",
    "do_get_goal",
    "do_get_portfolio",
    "do_get_strategy_map",
    "do_list_goals",
    "do_list_portfolios",
    "do_unlink_goal_project",
    "do_unlink_goal_task",
    "do_unlink_portfolio_project",
    "do_update_goal",
    "do_update_portfolio",
    "get_goal",
    "get_portfolio",
    "get_strategy_map",
    "list_goals",
    "list_portfolios",
    "register_writes",
]
