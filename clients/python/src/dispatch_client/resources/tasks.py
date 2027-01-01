"""``tasks`` resource."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ..executor import OperationResult
from ..models import (
    ApprovalCancel,
    ApprovalDecisionCreate,
    ApprovalRequestCreate,
    RecurrenceUpsert,
    TaskCreate,
    TaskMove,
    TaskPatch,
)

__all__ = ["TasksResource"]


class TasksResource:
    """Typed wrappers for the ``tasks.*`` operations."""

    operation_ids: tuple[str, ...] = (
        "tasks.create",
        "tasks.get",
        "tasks.update",
        "tasks.move",
        "tasks.list",
        "tasks.list_mine",
        "tasks.delete",
        "tasks.get_recurrence",
        "tasks.set_recurrence",
        "tasks.delete_recurrence",
        "tasks.assignees.add",
        "tasks.assignees.remove",
        "tasks.assignees.set_primary",
        "tasks.approval.get",
        "tasks.approval.request",
        "tasks.approval.decide",
        "tasks.approval.cancel",
        "approvals.list",
    )

    def __init__(self, execute: Callable[..., OperationResult]) -> None:
        self._execute = execute

    def create(
        self,
        project_id: int,
        body: TaskCreate,
        *,
        idempotency_key: str | None = None,
    ) -> OperationResult:
        """Create a task, or a subtask via ``parent_task_id`` (``tasks.create``)."""
        return self._execute(
            "tasks.create",
            path_params={"project_id": project_id},
            body=body,
            idempotency_key=idempotency_key,
        )

    def get(self, task_id: int) -> OperationResult:
        """Get one task with detail (``tasks.get``)."""
        return self._execute("tasks.get", path_params={"task_id": task_id})

    def update(self, task_id: int, body: TaskPatch) -> OperationResult:
        """Update a task (``tasks.update``)."""
        return self._execute("tasks.update", path_params={"task_id": task_id}, body=body)

    def move(self, task_id: int, body: TaskMove) -> OperationResult:
        """Move a task (``tasks.move``)."""
        return self._execute("tasks.move", path_params={"task_id": task_id}, body=body)

    def list(self, project_id: int, **filters: Any) -> OperationResult:
        """List a project's tasks with optional filters (``tasks.list``)."""
        return self._execute("tasks.list", path_params={"project_id": project_id}, query=filters)

    def list_mine(self, **filters: Any) -> OperationResult:
        """List tasks assigned to the current user across accessible projects (``tasks.list_mine``)."""
        return self._execute("tasks.list_mine", query=filters)

    def delete(self, task_id: int) -> OperationResult:
        """Delete a task; the response is 204 with no body (``tasks.delete``)."""
        return self._execute("tasks.delete", path_params={"task_id": task_id})

    def get_recurrence(self, task_id: int) -> OperationResult:
        """Get a task's recurrence rule (``tasks.get_recurrence``)."""
        return self._execute("tasks.get_recurrence", path_params={"task_id": task_id})

    def set_recurrence(self, task_id: int, body: RecurrenceUpsert) -> OperationResult:
        """Create or replace a recurrence rule (``tasks.set_recurrence``)."""
        return self._execute("tasks.set_recurrence", path_params={"task_id": task_id}, body=body)

    def delete_recurrence(self, task_id: int, *, version: int) -> OperationResult:
        """Remove a recurrence rule; 204 with no body (``tasks.delete_recurrence``)."""
        return self._execute(
            "tasks.delete_recurrence",
            path_params={"task_id": task_id},
            query={"version": version},
        )

    def add_assignee(self, task_id: int, user_id: int) -> OperationResult:
        """Add an assignee; 204 with no body (``tasks.assignees.add``)."""
        return self._execute(
            "tasks.assignees.add", path_params={"task_id": task_id, "user_id": user_id}
        )

    def remove_assignee(self, task_id: int, user_id: int) -> OperationResult:
        """Remove an assignee; 204 with no body (``tasks.assignees.remove``)."""
        return self._execute(
            "tasks.assignees.remove", path_params={"task_id": task_id, "user_id": user_id}
        )

    def get_approval(self, task_id: int) -> OperationResult:
        """Get a task's approval (tasks.approval.get)."""
        return self._execute("tasks.approval.get", path_params={"task_id": task_id})

    def request_approval(self, task_id: int, body: ApprovalRequestCreate) -> OperationResult:
        """Request approval (tasks.approval.request)."""
        return self._execute("tasks.approval.request", path_params={"task_id": task_id}, body=body)

    def decide_approval(self, task_id: int, body: ApprovalDecisionCreate) -> OperationResult:
        """Approve/request changes/reject (tasks.approval.decide)."""
        return self._execute("tasks.approval.decide", path_params={"task_id": task_id}, body=body)

    def cancel_approval(self, task_id: int, body: ApprovalCancel) -> OperationResult:
        """Cancel a pending request (tasks.approval.cancel)."""
        return self._execute("tasks.approval.cancel", path_params={"task_id": task_id}, body=body)

    def list_approvals(self, **filters: Any) -> OperationResult:
        """List approvals across visible projects (approvals.list)."""
        return self._execute("approvals.list", query=filters)

    def set_primary_assignee(self, task_id: int, user_id: int) -> OperationResult:
        """Mark an assignee primary; 204 (``tasks.assignees.set_primary``)."""
        return self._execute(
            "tasks.assignees.set_primary",
            path_params={"task_id": task_id, "user_id": user_id},
        )
