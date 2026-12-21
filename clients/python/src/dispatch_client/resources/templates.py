"""``templates`` resource: project and task template libraries."""

from __future__ import annotations

from collections.abc import Callable

from ..executor import OperationResult
from ..models import (
    ProjectTemplateCreate,
    ProjectTemplateInstantiate,
    ProjectTemplatePatch,
    TaskTemplateCreate,
    TaskTemplateInstantiate,
    TaskTemplatePatch,
)

__all__ = ["TemplatesResource"]


class TemplatesResource:
    """Typed wrappers for the ``project_templates.*`` and ``task_templates.*``
    operations."""

    operation_ids: tuple[str, ...] = (
        "project_templates.list",
        "project_templates.create",
        "project_templates.get",
        "project_templates.update",
        "project_templates.delete",
        "project_templates.instantiate",
        "task_templates.list",
        "task_templates.create",
        "task_templates.get",
        "task_templates.update",
        "task_templates.delete",
        "task_templates.instantiate",
    )

    def __init__(self, execute: Callable[..., OperationResult]) -> None:
        self._execute = execute

    def list_project_templates(
        self, workspace_id: int, *, include_archived: bool = False
    ) -> OperationResult:
        """List a workspace's project templates (``project_templates.list``)."""
        return self._execute(
            "project_templates.list",
            path_params={"workspace_id": workspace_id},
            query={"include_archived": include_archived},
        )

    def create_project_template(
        self, workspace_id: int, body: ProjectTemplateCreate
    ) -> OperationResult:
        """Save a project as a template (``project_templates.create``)."""
        return self._execute(
            "project_templates.create",
            path_params={"workspace_id": workspace_id},
            body=body,
        )

    def get_project_template(self, workspace_id: int, template_id: int) -> OperationResult:
        """Get one project template with its snapshot (``project_templates.get``)."""
        return self._execute(
            "project_templates.get",
            path_params={"workspace_id": workspace_id, "template_id": template_id},
        )

    def update_project_template(
        self, workspace_id: int, template_id: int, body: ProjectTemplatePatch
    ) -> OperationResult:
        """Rename/describe/archive a project template (``project_templates.update``)."""
        return self._execute(
            "project_templates.update",
            path_params={"workspace_id": workspace_id, "template_id": template_id},
            body=body,
        )

    def delete_project_template(self, workspace_id: int, template_id: int) -> OperationResult:
        """Delete a project template; 204 (``project_templates.delete``)."""
        return self._execute(
            "project_templates.delete",
            path_params={"workspace_id": workspace_id, "template_id": template_id},
        )

    def instantiate_project_template(
        self,
        workspace_id: int,
        template_id: int,
        body: ProjectTemplateInstantiate,
        *,
        idempotency_key: str | None = None,
    ) -> OperationResult:
        """Create a project from a template (``project_templates.instantiate``)."""
        return self._execute(
            "project_templates.instantiate",
            path_params={"workspace_id": workspace_id, "template_id": template_id},
            body=body,
            idempotency_key=idempotency_key,
        )

    def list_task_templates(
        self, workspace_id: int, *, include_archived: bool = False
    ) -> OperationResult:
        """List a workspace's task templates (``task_templates.list``)."""
        return self._execute(
            "task_templates.list",
            path_params={"workspace_id": workspace_id},
            query={"include_archived": include_archived},
        )

    def create_task_template(self, workspace_id: int, body: TaskTemplateCreate) -> OperationResult:
        """Create a reusable task definition (``task_templates.create``)."""
        return self._execute(
            "task_templates.create",
            path_params={"workspace_id": workspace_id},
            body=body,
        )

    def get_task_template(self, workspace_id: int, template_id: int) -> OperationResult:
        """Get one task template (``task_templates.get``)."""
        return self._execute(
            "task_templates.get",
            path_params={"workspace_id": workspace_id, "template_id": template_id},
        )

    def update_task_template(
        self, workspace_id: int, template_id: int, body: TaskTemplatePatch
    ) -> OperationResult:
        """Edit a task template (``task_templates.update``)."""
        return self._execute(
            "task_templates.update",
            path_params={"workspace_id": workspace_id, "template_id": template_id},
            body=body,
        )

    def delete_task_template(self, workspace_id: int, template_id: int) -> OperationResult:
        """Delete a task template; 204 (``task_templates.delete``)."""
        return self._execute(
            "task_templates.delete",
            path_params={"workspace_id": workspace_id, "template_id": template_id},
        )

    def instantiate_task_template(
        self,
        project_id: int,
        template_id: int,
        body: TaskTemplateInstantiate,
        *,
        idempotency_key: str | None = None,
    ) -> OperationResult:
        """Create a task and subtasks from a template (``task_templates.instantiate``)."""
        return self._execute(
            "task_templates.instantiate",
            path_params={"project_id": project_id, "template_id": template_id},
            body=body,
            idempotency_key=idempotency_key,
        )
