"""Automation rule and run-log tools (EAB-91).

Rules are validated by the Dispatch API against live rows, so these tools
carry the authored JSON (trigger, conditions, actions) through unchanged and
surface the API's 422 problem detail when something does not resolve. Delete
is destructive and takes the shared dry-run/confirm/plan-token gate; manual
run and retry are ordinary writes because the scheduler executes them.
"""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import Field

from dispatch_mcp import idempotency, runtime, safety
from dispatch_mcp.client import DispatchClient
from dispatch_mcp.helpers._shared import (
    deleted,
    destructive_gate,
    one,
    paged_all,
    paged_offset,
    require_mutable,
    write,
)
from dispatch_mcp.results import DeletedResult, ListResult
from dispatch_mcp.schema import (
    Confirm,
    DestructiveDryRun,
    Detail,
    IdempotencyKey,
    Limit,
    Page,
    PlanToken,
    ProjectId,
    TaskId,
    WorkspaceId,
)

RuleId = Annotated[
    int,
    Field(description="Automation rule id.", ge=1),
]

RunId = Annotated[
    int,
    Field(description="Automation run id within the rule.", ge=1),
]

RunStatus = Annotated[
    str | None,
    Field(
        description=(
            "Optional run status filter: pending, running, succeeded, failed, "
            "skipped or dead_letter."
        )
    ),
]

RuleVersion = Annotated[
    int,
    Field(
        description=(
            "The rule version you last read (optimistic concurrency); a stale "
            "version returns CONFLICT with the current state."
        ),
        ge=1,
    ),
]

TriggerName = Annotated[
    str,
    Field(
        description=(
            "Trigger: task.created, task.updated, task.status_changed, "
            "task.due_soon, task.overdue, comment.added, form.submitted "
            "(reserved) or scheduled. Call get_automation_catalog for the "
            "current list."
        ),
        min_length=1,
        max_length=50,
    ),
]

ActionList = Annotated[
    list[dict[str, Any]],
    Field(
        description=(
            "Ordered actions, each an object with a type (assign, add_assignee, "
            "set_status, set_priority, set_due_date, set_start_date, add_tags, "
            "remove_tags, add_watcher, add_comment, notify, create_task, "
            "call_webhook, set_board, set_custom_field) and that type's fields. "
            "The API validates every referenced id against the project."
        ),
        min_length=1,
        max_length=25,
    ),
]

ConditionsInput = Annotated[
    dict[str, Any] | None,
    Field(
        description=(
            "Condition tree: {match: all|any, items: [{field, op, value, key?}]}. "
            "Fields: status, category, assignee, co_assignee, priority, tags, "
            "custom_field, due_date, start_date, title, description."
        )
    ),
]

TriggerConfigInput = Annotated[
    dict[str, Any] | None,
    Field(
        description=(
            "Time-trigger options: interval_minutes (15-10080) for scheduled, "
            "due_within_days (1-30) for task.due_soon."
        )
    ),
]

RuleDescription = Annotated[
    str | None,
    Field(description="Optional rule description (max 2000 characters)."),
]


def do_get_automation_catalog(client: DispatchClient) -> dict[str, Any]:
    return one(client, "GET", "/automation-catalog")


def do_list_automation_rules(
    client: DispatchClient, project_id: int, page: int = 1, limit: int = 20
) -> ListResult:
    # GET /projects/{project_id}/automation-rules is unpaginated server-side.
    return paged_all(
        client, "GET", f"/projects/{project_id}/automation-rules", page=page, limit=limit
    )


def do_get_automation_rule(client: DispatchClient, project_id: int, rule_id: int) -> dict[str, Any]:
    return one(client, "GET", f"/projects/{project_id}/automation-rules/{rule_id}")


def do_list_automation_runs(
    client: DispatchClient,
    rule_id: int,
    status: str | None = None,
    page: int = 1,
    limit: int = 20,
) -> ListResult:
    params: dict[str, Any] = {}
    if status is not None:
        params["status"] = status
    return paged_offset(
        client,
        "GET",
        f"/automation-rules/{rule_id}/runs",
        params=params or None,
        page=page,
        limit=limit,
    )


def do_get_automation_run(client: DispatchClient, rule_id: int, run_id: int) -> dict[str, Any]:
    return one(client, "GET", f"/automation-rules/{rule_id}/runs/{run_id}")


def _rule_body(
    *,
    name: str,
    trigger: str,
    actions: list[dict[str, Any]],
    description: str | None,
    conditions: dict[str, Any] | None,
    trigger_config: dict[str, Any] | None,
    is_enabled: bool | None,
    run_as_user_id: int | None,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "name": name,
        "trigger": trigger,
        "actions": actions,
    }
    if description is not None:
        body["description"] = description
    if conditions is not None:
        body["conditions"] = conditions
    if trigger_config is not None:
        body["trigger_config"] = trigger_config
    if is_enabled is not None:
        body["is_enabled"] = is_enabled
    if run_as_user_id is not None:
        body["run_as_user_id"] = run_as_user_id
    return body


def do_create_automation_rule(
    client: DispatchClient,
    project_id: int,
    name: str,
    trigger: str,
    actions: list[dict[str, Any]],
    description: str | None = None,
    conditions: dict[str, Any] | None = None,
    trigger_config: dict[str, Any] | None = None,
    is_enabled: bool = True,
    run_as_user_id: int | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    body = _rule_body(
        name=name,
        trigger=trigger,
        actions=actions,
        description=description,
        conditions=conditions,
        trigger_config=trigger_config,
        is_enabled=is_enabled,
        run_as_user_id=run_as_user_id,
    )

    def call() -> dict[str, Any]:
        return write(client, "POST", f"/projects/{project_id}/automation-rules", json=body)

    return idempotency.run(
        "create_automation_rule",
        idempotency_key,
        {"project_id": project_id, **body},
        call,
    )


def do_update_automation_rule(
    client: DispatchClient,
    project_id: int,
    rule_id: int,
    version: int,
    name: str | None = None,
    trigger: str | None = None,
    actions: list[dict[str, Any]] | None = None,
    description: str | None = None,
    conditions: dict[str, Any] | None = None,
    trigger_config: dict[str, Any] | None = None,
    is_enabled: bool | None = None,
    run_as_user_id: int | None = None,
    clear_description: bool = False,
    clear_run_as: bool = False,
) -> dict[str, Any]:
    require_mutable(
        "update_automation_rule",
        name=name,
        trigger=trigger,
        actions=actions,
        description=description,
        conditions=conditions,
        trigger_config=trigger_config,
        is_enabled=is_enabled,
        run_as_user_id=run_as_user_id,
        clear_description=clear_description or None,
        clear_run_as=clear_run_as or None,
    )
    body: dict[str, Any] = {"version": version}
    for key, value in (
        ("name", name),
        ("trigger", trigger),
        ("actions", actions),
        ("description", description),
        ("conditions", conditions),
        ("trigger_config", trigger_config),
        ("is_enabled", is_enabled),
        ("run_as_user_id", run_as_user_id),
    ):
        if value is not None:
            body[key] = value
    if clear_description:
        body["description"] = None
    if clear_run_as:
        body["run_as_user_id"] = None
    return write(
        client,
        "PATCH",
        f"/projects/{project_id}/automation-rules/{rule_id}",
        json=body,
    )


def _delete_automation_rule_plan(
    client: DispatchClient, project_id: int, rule_id: int
) -> safety.Plan:
    rule = one(client, "GET", f"/projects/{project_id}/automation-rules/{rule_id}")
    target = {
        key: rule[key]
        for key in ("id", "project_id", "name", "trigger", "is_enabled", "version", "updated_at")
        if rule.get(key) is not None
    }
    return safety.Plan(
        tool="delete_automation_rule",
        action="delete automation rule",
        arguments={"project_id": project_id, "rule_id": rule_id},
        target=target,
        note="Its run log is deleted with it and the rule stops firing immediately.",
    )


def do_delete_automation_rule(
    client: DispatchClient,
    project_id: int,
    rule_id: int,
    confirm: bool = False,
    dry_run: bool = False,
    plan_token: str | None = None,
) -> DeletedResult:
    gate = destructive_gate(
        "delete_automation_rule",
        confirm=confirm,
        dry_run=dry_run,
        plan_token=plan_token,
        plan=lambda: _delete_automation_rule_plan(client, project_id, rule_id),
    )
    if gate is not None:
        return gate
    return deleted(client, "DELETE", f"/projects/{project_id}/automation-rules/{rule_id}")


def do_duplicate_automation_rule(
    client: DispatchClient, project_id: int, rule_id: int
) -> dict[str, Any]:
    return write(client, "POST", f"/projects/{project_id}/automation-rules/{rule_id}/duplicate")


def do_dry_run_automation_rule(
    client: DispatchClient,
    rule_id: int,
    task_id: int | None = None,
    sample: dict[str, Any] | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {}
    if task_id is not None:
        body["task_id"] = task_id
    if sample is not None:
        body["sample"] = sample
    return write(client, "POST", f"/automation-rules/{rule_id}/dry-run", json=body)


def do_run_automation_rule(
    client: DispatchClient, rule_id: int, task_id: int | None = None
) -> dict[str, Any]:
    params = {"task_id": task_id} if task_id is not None else None
    return write(client, "POST", f"/automation-rules/{rule_id}/run", params=params)


def do_retry_automation_run(client: DispatchClient, rule_id: int, run_id: int) -> dict[str, Any]:
    return write(client, "POST", f"/automation-rules/{rule_id}/runs/{run_id}/retry")


def do_list_workspace_automation_rules(
    client: DispatchClient, workspace_id: int, page: int = 1, limit: int = 20
) -> ListResult:
    return paged_all(
        client, "GET", f"/workspaces/{workspace_id}/automation-rules", page=page, limit=limit
    )


def do_create_workspace_automation_rule(
    client: DispatchClient,
    workspace_id: int,
    name: str,
    trigger: str,
    actions: list[dict[str, Any]],
    description: str | None = None,
    conditions: dict[str, Any] | None = None,
    trigger_config: dict[str, Any] | None = None,
    is_enabled: bool = True,
    run_as_user_id: int | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    body = _rule_body(
        name=name,
        trigger=trigger,
        actions=actions,
        description=description,
        conditions=conditions,
        trigger_config=trigger_config,
        is_enabled=is_enabled,
        run_as_user_id=run_as_user_id,
    )

    def call() -> dict[str, Any]:
        return write(client, "POST", f"/workspaces/{workspace_id}/automation-rules", json=body)

    return idempotency.run(
        "create_workspace_automation_rule",
        idempotency_key,
        {"workspace_id": workspace_id, **body},
        call,
    )


def do_get_workspace_automation_rule(
    client: DispatchClient, workspace_id: int, rule_id: int
) -> dict[str, Any]:
    return one(client, "GET", f"/workspaces/{workspace_id}/automation-rules/{rule_id}")


def do_update_workspace_automation_rule(
    client: DispatchClient,
    workspace_id: int,
    rule_id: int,
    version: int,
    name: str | None = None,
    trigger: str | None = None,
    actions: list[dict[str, Any]] | None = None,
    description: str | None = None,
    conditions: dict[str, Any] | None = None,
    trigger_config: dict[str, Any] | None = None,
    is_enabled: bool | None = None,
    run_as_user_id: int | None = None,
    clear_description: bool = False,
    clear_run_as: bool = False,
) -> dict[str, Any]:
    require_mutable(
        "update_workspace_automation_rule",
        name=name,
        trigger=trigger,
        actions=actions,
        description=description,
        conditions=conditions,
        trigger_config=trigger_config,
        is_enabled=is_enabled,
        run_as_user_id=run_as_user_id,
        clear_description=clear_description or None,
        clear_run_as=clear_run_as or None,
    )
    body: dict[str, Any] = {"version": version}
    for key, value in (
        ("name", name),
        ("trigger", trigger),
        ("actions", actions),
        ("description", description),
        ("conditions", conditions),
        ("trigger_config", trigger_config),
        ("is_enabled", is_enabled),
        ("run_as_user_id", run_as_user_id),
    ):
        if value is not None:
            body[key] = value
    if clear_description:
        body["description"] = None
    if clear_run_as:
        body["run_as_user_id"] = None
    return write(
        client,
        "PATCH",
        f"/workspaces/{workspace_id}/automation-rules/{rule_id}",
        json=body,
    )


def _delete_workspace_automation_rule_plan(
    client: DispatchClient, workspace_id: int, rule_id: int
) -> safety.Plan:
    rule = one(client, "GET", f"/workspaces/{workspace_id}/automation-rules/{rule_id}")
    target = {
        key: rule[key]
        for key in ("id", "workspace_id", "name", "trigger", "is_enabled", "version", "updated_at")
        if rule.get(key) is not None
    }
    return safety.Plan(
        tool="delete_workspace_automation_rule",
        action="delete workspace automation rule",
        arguments={"workspace_id": workspace_id, "rule_id": rule_id},
        target=target,
        note="Its run log is deleted with it and the rule stops firing immediately.",
    )


def do_delete_workspace_automation_rule(
    client: DispatchClient,
    workspace_id: int,
    rule_id: int,
    confirm: bool = False,
    dry_run: bool = False,
    plan_token: str | None = None,
) -> DeletedResult:
    gate = destructive_gate(
        "delete_workspace_automation_rule",
        confirm=confirm,
        dry_run=dry_run,
        plan_token=plan_token,
        plan=lambda: _delete_workspace_automation_rule_plan(client, workspace_id, rule_id),
    )
    if gate is not None:
        return gate
    return deleted(client, "DELETE", f"/workspaces/{workspace_id}/automation-rules/{rule_id}")


# --- read tools (registered at import) -----------------------------------------


@runtime.tool(annotations=runtime.READ_ONLY)
def get_automation_catalog(*, detail: Detail = "detailed") -> dict[str, Any]:
    """Get trigger/condition/operator/action vocab. Not rules; see list_automation_rules."""
    return do_get_automation_catalog(runtime.get_client())


@runtime.tool(annotations=runtime.READ_ONLY)
def list_automation_rules(
    project_id: ProjectId,
    page: Page = 1,
    limit: Limit = 20,
    *,
    detail: Detail = "detailed",
) -> ListResult:
    """List project + workspace automation rules (admin+). Not runs; see list_automation_runs."""
    return do_list_automation_rules(runtime.get_client(), project_id, page, limit)


@runtime.tool(annotations=runtime.READ_ONLY)
def get_automation_rule(
    project_id: ProjectId,
    rule_id: RuleId,
    *,
    detail: Detail = "detailed",
) -> dict[str, Any]:
    """Get one project automation rule. Not workspace rules; see get_workspace_automation_rule."""
    return do_get_automation_rule(runtime.get_client(), project_id, rule_id)


@runtime.tool(annotations=runtime.READ_ONLY)
def list_automation_runs(
    rule_id: RuleId,
    status: RunStatus = None,
    page: Page = 1,
    limit: Limit = 20,
    *,
    detail: Detail = "detailed",
) -> ListResult:
    """List a rule's runs (paginated, optional status). Not config; see get_automation_rule."""
    return do_list_automation_runs(runtime.get_client(), rule_id, status, page, limit)


@runtime.tool(annotations=runtime.READ_ONLY)
def get_automation_run(
    rule_id: RuleId,
    run_id: RunId,
    *,
    detail: Detail = "detailed",
) -> dict[str, Any]:
    """Get one automation run with per-action results. Not config; see get_automation_rule."""
    return do_get_automation_run(runtime.get_client(), rule_id, run_id)


@runtime.tool(annotations=runtime.READ_ONLY)
def list_workspace_automation_rules(
    workspace_id: WorkspaceId,
    page: Page = 1,
    limit: Limit = 20,
    *,
    detail: Detail = "detailed",
) -> ListResult:
    """List workspace-wide automation rules (admin+). Not project rules."""
    return do_list_workspace_automation_rules(runtime.get_client(), workspace_id, page, limit)


@runtime.tool(annotations=runtime.READ_ONLY)
def get_workspace_automation_rule(
    workspace_id: WorkspaceId,
    rule_id: RuleId,
    *,
    detail: Detail = "detailed",
) -> dict[str, Any]:
    """Get one workspace automation rule (admin+). Not project rules."""
    return do_get_workspace_automation_rule(runtime.get_client(), workspace_id, rule_id)


@runtime.tool(annotations=runtime.READ_ONLY)
def dry_run_automation_rule(
    rule_id: RuleId,
    task_id: TaskId | None = None,
    sample: dict[str, Any] | None = None,
    *,
    detail: Detail = "detailed",
) -> dict[str, Any]:
    """Preview condition score and actions (no writes). Not a run; see run_automation_rule."""
    return do_dry_run_automation_rule(runtime.get_client(), rule_id, task_id, sample)


# --- write tools (registered by register_writes) -------------------------------


def _register_create_automation_rule() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def create_automation_rule(
        project_id: ProjectId,
        name: str,
        trigger: TriggerName,
        actions: ActionList,
        description: RuleDescription = None,
        conditions: ConditionsInput = None,
        trigger_config: TriggerConfigInput = None,
        is_enabled: bool = True,
        run_as_user_id: int | None = None,
        idempotency_key: IdempotencyKey = None,
    ) -> dict[str, Any]:
        """Create a project automation rule (API validates refs). Not a workspace rule."""
        return do_create_automation_rule(
            runtime.get_client(),
            project_id,
            name,
            trigger,
            actions,
            description,
            conditions,
            trigger_config,
            is_enabled,
            run_as_user_id,
            idempotency_key,
        )


def _register_update_automation_rule() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def update_automation_rule(
        project_id: ProjectId,
        rule_id: RuleId,
        version: RuleVersion,
        name: str | None = None,
        trigger: TriggerName | None = None,
        actions: ActionList | None = None,
        description: RuleDescription = None,
        conditions: ConditionsInput = None,
        trigger_config: TriggerConfigInput = None,
        is_enabled: bool | None = None,
        run_as_user_id: int | None = None,
        clear_description: bool = False,
        clear_run_as: bool = False,
    ) -> dict[str, Any]:
        """Update a project rule (>=1 field; version required). Not a workspace rule."""
        return do_update_automation_rule(
            runtime.get_client(),
            project_id,
            rule_id,
            version,
            name,
            trigger,
            actions,
            description,
            conditions,
            trigger_config,
            is_enabled,
            run_as_user_id,
            clear_description,
            clear_run_as,
        )


def _register_delete_automation_rule() -> None:
    @runtime.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def delete_automation_rule(
        project_id: ProjectId,
        rule_id: RuleId,
        confirm: Confirm = False,
        dry_run: DestructiveDryRun = False,
        plan_token: PlanToken = None,
    ) -> DeletedResult:
        """Delete project rule + run log; dry_run previews, confirm=true. Not workspace."""
        return do_delete_automation_rule(
            runtime.get_client(), project_id, rule_id, confirm, dry_run, plan_token
        )


def _register_duplicate_automation_rule() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def duplicate_automation_rule(project_id: ProjectId, rule_id: RuleId) -> dict[str, Any]:
        """Copy a project rule as a paused draft. Not workspace rule creation."""
        return do_duplicate_automation_rule(runtime.get_client(), project_id, rule_id)


def _register_run_automation_rule() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def run_automation_rule(rule_id: RuleId, task_id: TaskId | None = None) -> dict[str, Any]:
        """Queue a manual run (optional task_id). Not a dry run; see dry_run_automation_rule."""
        return do_run_automation_rule(runtime.get_client(), rule_id, task_id)


def _register_retry_automation_run() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def retry_automation_run(rule_id: RuleId, run_id: RunId) -> dict[str, Any]:
        """Requeue a failed/finished run. Not a manual rule run; see run_automation_rule."""
        return do_retry_automation_run(runtime.get_client(), rule_id, run_id)


def _register_create_workspace_automation_rule() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def create_workspace_automation_rule(
        workspace_id: WorkspaceId,
        name: str,
        trigger: TriggerName,
        actions: ActionList,
        description: RuleDescription = None,
        conditions: ConditionsInput = None,
        trigger_config: TriggerConfigInput = None,
        is_enabled: bool = True,
        run_as_user_id: int | None = None,
        idempotency_key: IdempotencyKey = None,
    ) -> dict[str, Any]:
        """Create a workspace-wide rule (admin+). Not a project rule."""
        return do_create_workspace_automation_rule(
            runtime.get_client(),
            workspace_id,
            name,
            trigger,
            actions,
            description,
            conditions,
            trigger_config,
            is_enabled,
            run_as_user_id,
            idempotency_key,
        )


def _register_update_workspace_automation_rule() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def update_workspace_automation_rule(
        workspace_id: WorkspaceId,
        rule_id: RuleId,
        version: RuleVersion,
        name: str | None = None,
        trigger: TriggerName | None = None,
        actions: ActionList | None = None,
        description: RuleDescription = None,
        conditions: ConditionsInput = None,
        trigger_config: TriggerConfigInput = None,
        is_enabled: bool | None = None,
        run_as_user_id: int | None = None,
        clear_description: bool = False,
        clear_run_as: bool = False,
    ) -> dict[str, Any]:
        """Update a workspace-wide rule (version required). Not project rules."""
        return do_update_workspace_automation_rule(
            runtime.get_client(),
            workspace_id,
            rule_id,
            version,
            name,
            trigger,
            actions,
            description,
            conditions,
            trigger_config,
            is_enabled,
            run_as_user_id,
            clear_description,
            clear_run_as,
        )


def _register_delete_workspace_automation_rule() -> None:
    @runtime.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def delete_workspace_automation_rule(
        workspace_id: WorkspaceId,
        rule_id: RuleId,
        confirm: Confirm = False,
        dry_run: DestructiveDryRun = False,
        plan_token: PlanToken = None,
    ) -> DeletedResult:
        """Delete workspace rule + run log; dry_run previews, confirm=true."""
        return do_delete_workspace_automation_rule(
            runtime.get_client(), workspace_id, rule_id, confirm, dry_run, plan_token
        )


_WRITE_REGISTRARS = (
    _register_create_automation_rule,
    _register_update_automation_rule,
    _register_delete_automation_rule,
    _register_duplicate_automation_rule,
    _register_run_automation_rule,
    _register_retry_automation_run,
    _register_create_workspace_automation_rule,
    _register_update_workspace_automation_rule,
    _register_delete_workspace_automation_rule,
)


def register_writes() -> None:
    """Register this domain's write tools (idempotency is handled centrally)."""
    for register in _WRITE_REGISTRARS:
        register()


__all__ = [
    "RuleId",
    "RunId",
    "do_create_automation_rule",
    "do_create_workspace_automation_rule",
    "do_delete_automation_rule",
    "do_delete_workspace_automation_rule",
    "do_dry_run_automation_rule",
    "do_duplicate_automation_rule",
    "do_get_automation_catalog",
    "do_get_automation_rule",
    "do_get_automation_run",
    "do_get_workspace_automation_rule",
    "do_list_automation_rules",
    "do_list_automation_runs",
    "do_list_workspace_automation_rules",
    "do_retry_automation_run",
    "do_run_automation_rule",
    "do_update_automation_rule",
    "do_update_workspace_automation_rule",
    "get_automation_catalog",
    "get_automation_rule",
    "get_automation_run",
    "get_workspace_automation_rule",
    "list_automation_rules",
    "list_automation_runs",
    "list_workspace_automation_rules",
    "register_writes",
]
