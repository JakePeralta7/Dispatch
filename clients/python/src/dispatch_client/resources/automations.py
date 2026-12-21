"""automations resource: rules, dry runs and the run log (EAB-91)."""

from __future__ import annotations

from collections.abc import Callable

from ..executor import OperationResult
from ..models import AutomationDryRunRequest, AutomationRuleCreate, AutomationRulePatch

__all__ = ["AutomationsResource"]


class AutomationsResource:
    """Typed wrappers for the automation_* operations."""

    operation_ids: tuple[str, ...] = (
        "automation_catalog.list",
        "automation_rules.list",
        "automation_rules.create",
        "automation_rules.get",
        "automation_rules.update",
        "automation_rules.delete",
        "automation_rules.duplicate",
        "automation_rules.dry_run",
        "automation_rules.run",
        "automation_runs.list",
        "automation_runs.get",
        "automation_runs.retry",
        "workspace_automation_rules.list",
        "workspace_automation_rules.create",
        "workspace_automation_rules.get",
        "workspace_automation_rules.update",
        "workspace_automation_rules.delete",
    )

    def __init__(self, execute: Callable[..., OperationResult]) -> None:
        self._execute = execute

    def catalog(self) -> OperationResult:
        """Trigger/field/operator/action vocabulary for builders."""
        return self._execute("automation_catalog.list")

    def list_rules(self, project_id: int) -> OperationResult:
        """Project rules plus applicable workspace rules (admin+)."""
        return self._execute("automation_rules.list", path_params={"project_id": project_id})

    def create_rule(self, project_id: int, body: AutomationRuleCreate) -> OperationResult:
        """Create a project-scoped rule."""
        return self._execute(
            "automation_rules.create", path_params={"project_id": project_id}, body=body
        )

    def get_rule(self, project_id: int, rule_id: int) -> OperationResult:
        """Get one project rule."""
        return self._execute(
            "automation_rules.get",
            path_params={"project_id": project_id, "rule_id": rule_id},
        )

    def update_rule(
        self, project_id: int, rule_id: int, body: AutomationRulePatch
    ) -> OperationResult:
        """Edit a rule; the body version guards concurrency."""
        return self._execute(
            "automation_rules.update",
            path_params={"project_id": project_id, "rule_id": rule_id},
            body=body,
        )

    def delete_rule(
        self, project_id: int, rule_id: int, *, version: int | None = None
    ) -> OperationResult:
        """Delete a rule and its run log (204); version is an optional guard."""
        query = {} if version is None else {"version": version}
        return self._execute(
            "automation_rules.delete",
            path_params={"project_id": project_id, "rule_id": rule_id},
            query=query,
        )

    def duplicate_rule(self, project_id: int, rule_id: int) -> OperationResult:
        """Copy a rule as a paused draft."""
        return self._execute(
            "automation_rules.duplicate",
            path_params={"project_id": project_id, "rule_id": rule_id},
        )

    def dry_run(self, rule_id: int, body: AutomationDryRunRequest) -> OperationResult:
        """Score conditions and validate actions without writing."""
        return self._execute(
            "automation_rules.dry_run", path_params={"rule_id": rule_id}, body=body
        )

    def run_rule(self, rule_id: int, *, task_id: int | None = None) -> OperationResult:
        """Queue a manual run, optionally against one task."""
        query = {} if task_id is None else {"task_id": task_id}
        return self._execute("automation_rules.run", path_params={"rule_id": rule_id}, query=query)

    def list_runs(
        self,
        rule_id: int,
        *,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> OperationResult:
        """Newest-first run log with optional status filter."""
        query: dict[str, object] = {"limit": limit, "offset": offset}
        if status is not None:
            query["status"] = status
        return self._execute("automation_runs.list", path_params={"rule_id": rule_id}, query=query)

    def get_run(self, rule_id: int, run_id: int) -> OperationResult:
        """One run with per-action results, duration and error."""
        return self._execute(
            "automation_runs.get", path_params={"rule_id": rule_id, "run_id": run_id}
        )

    def retry_run(self, rule_id: int, run_id: int) -> OperationResult:
        """Requeue a finished run as a new attempt."""
        return self._execute(
            "automation_runs.retry", path_params={"rule_id": rule_id, "run_id": run_id}
        )

    def list_workspace_rules(self, workspace_id: int) -> OperationResult:
        """Workspace-wide rules (workspace admin+)."""
        return self._execute(
            "workspace_automation_rules.list", path_params={"workspace_id": workspace_id}
        )

    def create_workspace_rule(
        self, workspace_id: int, body: AutomationRuleCreate
    ) -> OperationResult:
        """Create a rule that applies to every project in the workspace."""
        return self._execute(
            "workspace_automation_rules.create",
            path_params={"workspace_id": workspace_id},
            body=body,
        )

    def get_workspace_rule(self, workspace_id: int, rule_id: int) -> OperationResult:
        """Get one workspace-wide rule."""
        return self._execute(
            "workspace_automation_rules.get",
            path_params={"workspace_id": workspace_id, "rule_id": rule_id},
        )

    def update_workspace_rule(
        self, workspace_id: int, rule_id: int, body: AutomationRulePatch
    ) -> OperationResult:
        """Edit a workspace-wide rule; the body version guards concurrency."""
        return self._execute(
            "workspace_automation_rules.update",
            path_params={"workspace_id": workspace_id, "rule_id": rule_id},
            body=body,
        )

    def delete_workspace_rule(
        self, workspace_id: int, rule_id: int, *, version: int | None = None
    ) -> OperationResult:
        """Delete a workspace-wide rule and its run log (204)."""
        query = {} if version is None else {"version": version}
        return self._execute(
            "workspace_automation_rules.delete",
            path_params={"workspace_id": workspace_id, "rule_id": rule_id},
            query=query,
        )
