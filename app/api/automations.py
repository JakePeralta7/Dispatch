"""Automation rule HTTP routes (EAB-91).

Handlers only translate FastAPI parameters into service calls. Authorization
(admin on the owning project or workspace, with the usual 404-for-invisible
rule), validation against live rows, caps, optimistic concurrency, run-log
reads and dry-run simulation all live in app.services.automations; execution
is the scheduler's automation.run job (app.services.automation_engine).
"""

from __future__ import annotations

from fastapi import APIRouter, Response

from app.api.deps import Caller, DbSession
from app.schemas.automations import (
    AutomationCatalogRead,
    AutomationDryRunRead,
    AutomationDryRunRequest,
    AutomationRuleCreate,
    AutomationRulePatch,
    AutomationRuleRead,
    AutomationRunRead,
)
from app.schemas.common import Items
from app.services import automations as automation_service

router = APIRouter(tags=["automations"])


@router.get("/automation-catalog", response_model=AutomationCatalogRead)
async def automation_catalog(current: Caller) -> AutomationCatalogRead:
    """Static trigger/field/operator/action vocabulary for builders and MCP."""
    return automation_service.automation_catalog()


@router.get(
    "/projects/{project_id}/automation-rules",
    response_model=Items[AutomationRuleRead],
)
async def list_project_rules(
    project_id: int, db: DbSession, current: Caller
) -> Items[AutomationRuleRead]:
    """Project rules plus workspace-wide rules that apply here (admin+)."""
    return await automation_service.list_project_rules(db, current.user, project_id)


@router.post(
    "/projects/{project_id}/automation-rules",
    response_model=AutomationRuleRead,
    status_code=201,
)
async def create_project_rule(
    project_id: int,
    payload: AutomationRuleCreate,
    db: DbSession,
    current: Caller,
) -> AutomationRuleRead:
    """Create a project-scoped rule (project admin+)."""
    return await automation_service.create_project_rule(db, current.user, project_id, payload)


@router.get(
    "/projects/{project_id}/automation-rules/{rule_id}",
    response_model=AutomationRuleRead,
)
async def get_project_rule(
    project_id: int, rule_id: int, db: DbSession, current: Caller
) -> AutomationRuleRead:
    """One project rule (admin+; another scope's id is 404)."""
    return await automation_service.get_project_rule(db, current.user, project_id, rule_id)


@router.patch(
    "/projects/{project_id}/automation-rules/{rule_id}",
    response_model=AutomationRuleRead,
)
async def update_project_rule(
    project_id: int,
    rule_id: int,
    payload: AutomationRulePatch,
    db: DbSession,
    current: Caller,
) -> AutomationRuleRead:
    """Edit a rule; the body's version is the optimistic-concurrency token."""
    return await automation_service.update_project_rule(
        db, current.user, project_id, rule_id, payload
    )


@router.delete("/projects/{project_id}/automation-rules/{rule_id}", status_code=204)
async def delete_project_rule(
    project_id: int,
    rule_id: int,
    db: DbSession,
    current: Caller,
    version: int | None = None,
) -> Response:
    """Delete a rule and its run log (admin+; optional version guard)."""
    await automation_service.delete_project_rule(
        db, current.user, project_id, rule_id, expected_version=version
    )
    return Response(status_code=204)


@router.post(
    "/projects/{project_id}/automation-rules/{rule_id}/duplicate",
    response_model=AutomationRuleRead,
    status_code=201,
)
async def duplicate_project_rule(
    project_id: int, rule_id: int, db: DbSession, current: Caller
) -> AutomationRuleRead:
    """Copy a rule as a paused draft (admin+)."""
    return await automation_service.duplicate_project_rule(db, current.user, project_id, rule_id)


@router.get(
    "/workspaces/{workspace_id}/automation-rules",
    response_model=Items[AutomationRuleRead],
)
async def list_workspace_rules(
    workspace_id: int, db: DbSession, current: Caller
) -> Items[AutomationRuleRead]:
    """Workspace-wide rules (workspace admin+)."""
    return await automation_service.list_workspace_rules(db, current.user, workspace_id)


@router.post(
    "/workspaces/{workspace_id}/automation-rules",
    response_model=AutomationRuleRead,
    status_code=201,
)
async def create_workspace_rule(
    workspace_id: int,
    payload: AutomationRuleCreate,
    db: DbSession,
    current: Caller,
) -> AutomationRuleRead:
    """Create a rule that applies to every project in the workspace (admin+)."""
    return await automation_service.create_workspace_rule(db, current.user, workspace_id, payload)


@router.get(
    "/workspaces/{workspace_id}/automation-rules/{rule_id}",
    response_model=AutomationRuleRead,
)
async def get_workspace_rule(
    workspace_id: int, rule_id: int, db: DbSession, current: Caller
) -> AutomationRuleRead:
    """One workspace-wide rule (workspace admin+)."""
    return await automation_service.get_workspace_rule(db, current.user, workspace_id, rule_id)


@router.patch(
    "/workspaces/{workspace_id}/automation-rules/{rule_id}",
    response_model=AutomationRuleRead,
)
async def update_workspace_rule(
    workspace_id: int,
    rule_id: int,
    payload: AutomationRulePatch,
    db: DbSession,
    current: Caller,
) -> AutomationRuleRead:
    """Edit a workspace-wide rule (workspace admin+; version required)."""
    return await automation_service.update_workspace_rule(
        db, current.user, workspace_id, rule_id, payload
    )


@router.delete("/workspaces/{workspace_id}/automation-rules/{rule_id}", status_code=204)
async def delete_workspace_rule(
    workspace_id: int,
    rule_id: int,
    db: DbSession,
    current: Caller,
    version: int | None = None,
) -> Response:
    """Delete a workspace-wide rule and its run log (admin+)."""
    await automation_service.delete_workspace_rule(
        db, current.user, workspace_id, rule_id, expected_version=version
    )
    return Response(status_code=204)


@router.get("/automation-rules/{rule_id}/runs", response_model=Items[AutomationRunRead])
async def list_rule_runs(
    rule_id: int,
    db: DbSession,
    current: Caller,
    status: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> Items[AutomationRunRead]:
    """Newest-first run log for a rule (admin on its scope)."""
    return await automation_service.list_rule_runs(
        db, current.user, rule_id, status=status, limit=limit, offset=offset
    )


@router.get("/automation-rules/{rule_id}/runs/{run_id}", response_model=AutomationRunRead)
async def get_rule_run(
    rule_id: int, run_id: int, db: DbSession, current: Caller
) -> AutomationRunRead:
    """One run with per-action results, duration and error."""
    return await automation_service.get_rule_run(db, current.user, rule_id, run_id)


@router.post(
    "/automation-rules/{rule_id}/runs/{run_id}/retry",
    response_model=AutomationRunRead,
    status_code=201,
)
async def retry_rule_run(
    rule_id: int, run_id: int, db: DbSession, current: Caller
) -> AutomationRunRead:
    """Requeue a finished run as a new attempt (admin on its scope)."""
    return await automation_service.retry_rule_run(db, current.user, rule_id, run_id)


@router.post(
    "/automation-rules/{rule_id}/run",
    response_model=AutomationRunRead,
    status_code=201,
)
async def run_rule_now(
    rule_id: int,
    db: DbSession,
    current: Caller,
    task_id: int | None = None,
) -> AutomationRunRead:
    """Queue a manual run, optionally against one task (admin on scope)."""
    return await automation_service.run_rule_now(db, current.user, rule_id, task_id=task_id)


@router.post(
    "/automation-rules/{rule_id}/dry-run",
    response_model=AutomationDryRunRead,
)
async def dry_run_rule(
    rule_id: int,
    payload: AutomationDryRunRequest,
    db: DbSession,
    current: Caller,
) -> AutomationDryRunRead:
    """Score conditions and validate the action plan without writing."""
    return await automation_service.dry_run_rule(db, current.user, rule_id, payload)
