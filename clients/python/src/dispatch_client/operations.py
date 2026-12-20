"""The default operation table, written as data.

Every entry is an :class:`~dispatch_client.registry.Operation`; the executor and
the resources read this metadata instead of branching on ids. Subtasks are
``tasks.create`` with ``parent_task_id`` set on the request model, so there is
no separate operation for them.

Every operation declares a typed response model. The one deliberate exception
is ``tasks.delete``: Dispatch answers ``204 No Content``, so there is no wire
schema to validate and the executor returns ``data=None``.
"""

from __future__ import annotations

from .models import (
    CommentCreate,
    CommentRead,
    ItemsCommentRead,
    ItemsStatusRead,
    ItemsTaskRead,
    ProjectRead,
    RecurrenceRead,
    RecurrenceUpsert,
    TaskCreate,
    TaskDetailRead,
    TaskMove,
    TaskPatch,
    TaskRead,
    UserRead,
)
from .registry import (
    IdempotencySupport,
    Operation,
    OperationRegistry,
    ReplaySemantics,
    Scope,
)

__all__ = ["OPERATIONS", "default_registry"]

OPERATIONS: tuple[Operation, ...] = (
    Operation(
        id="tasks.create",
        method="POST",
        path="/projects/{project_id}/tasks",
        resource="tasks",
        required_scope=Scope.WRITE,
        request_model=TaskCreate,
        response_model=TaskRead,
        idempotency=IdempotencySupport.OPTIONAL,
        replay=ReplaySemantics.HEADER,
        path_params=("project_id",),
        summary="Create a task in a project (subtasks pass parent_task_id).",
    ),
    Operation(
        id="tasks.get",
        method="GET",
        path="/tasks/{task_id}",
        resource="tasks",
        required_scope=Scope.READ,
        request_model=None,
        response_model=TaskDetailRead,
        retry_safe=True,
        path_params=("task_id",),
        summary="Get one task with its relations, subtasks and tags.",
    ),
    Operation(
        id="tasks.update",
        method="PATCH",
        path="/tasks/{task_id}",
        resource="tasks",
        required_scope=Scope.WRITE,
        request_model=TaskPatch,
        response_model=TaskRead,
        path_params=("task_id",),
        summary="Update a task; version conflicts surface as 409.",
    ),
    Operation(
        id="tasks.move",
        method="POST",
        path="/tasks/{task_id}/move",
        resource="tasks",
        required_scope=Scope.WRITE,
        request_model=TaskMove,
        response_model=TaskRead,
        path_params=("task_id",),
        summary="Move a task to a status and position.",
    ),
    Operation(
        id="tasks.list",
        method="GET",
        path="/projects/{project_id}/tasks",
        resource="tasks",
        required_scope=Scope.READ,
        request_model=None,
        response_model=ItemsTaskRead,
        retry_safe=True,
        path_params=("project_id",),
        summary="List the tasks of a project with optional filters.",
    ),
    Operation(
        id="tasks.delete",
        method="DELETE",
        path="/tasks/{task_id}",
        resource="tasks",
        required_scope=Scope.WRITE,
        request_model=None,
        response_model=None,  # 204 No Content: there is no wire schema to validate.
        retry_safe=True,
        retry_reason="DELETE is idempotent by contract",
        path_params=("task_id",),
        summary="Delete a task (204 No Content).",
    ),
    Operation(
        id="tasks.get_recurrence",
        method="GET",
        path="/tasks/{task_id}/recurrence",
        resource="tasks",
        required_scope=Scope.READ,
        request_model=None,
        response_model=RecurrenceRead,
        retry_safe=True,
        path_params=("task_id",),
        summary="Get a task's recurrence rule.",
    ),
    Operation(
        id="tasks.set_recurrence",
        method="PUT",
        path="/tasks/{task_id}/recurrence",
        resource="tasks",
        required_scope=Scope.WRITE,
        request_model=RecurrenceUpsert,
        response_model=RecurrenceRead,
        path_params=("task_id",),
        summary="Create or replace a task's recurrence rule (versioned by the task).",
    ),
    Operation(
        id="tasks.delete_recurrence",
        method="DELETE",
        path="/tasks/{task_id}/recurrence",
        resource="tasks",
        required_scope=Scope.WRITE,
        request_model=None,
        response_model=None,  # 204 No Content: there is no wire schema to validate.
        retry_safe=True,
        retry_reason="DELETE is idempotent by contract (version is the task's)",
        path_params=("task_id",),
        summary="Remove a task's recurrence rule (204 No Content).",
    ),
    Operation(
        id="statuses.list",
        method="GET",
        path="/projects/{project_id}/statuses",
        resource="statuses",
        required_scope=Scope.READ,
        request_model=None,
        response_model=ItemsStatusRead,
        retry_safe=True,
        path_params=("project_id",),
        summary="List the statuses of a project.",
    ),
    Operation(
        id="projects.get",
        method="GET",
        path="/projects/{project_id}",
        resource="projects",
        required_scope=Scope.READ,
        request_model=None,
        response_model=ProjectRead,
        retry_safe=True,
        path_params=("project_id",),
        summary="Get one project.",
    ),
    Operation(
        id="auth.me",
        method="GET",
        path="/auth/me",
        resource="auth",
        required_scope=Scope.READ,
        request_model=None,
        response_model=UserRead,
        retry_safe=True,
        summary="The authenticated user.",
    ),
    Operation(
        id="comments.list",
        method="GET",
        path="/tasks/{task_id}/comments",
        resource="comments",
        required_scope=Scope.READ,
        request_model=None,
        response_model=ItemsCommentRead,
        retry_safe=True,
        path_params=("task_id",),
        summary="List the comments of a task.",
    ),
    Operation(
        id="comments.create",
        method="POST",
        path="/tasks/{task_id}/comments",
        resource="comments",
        required_scope=Scope.WRITE,
        request_model=CommentCreate,
        response_model=CommentRead,
        path_params=("task_id",),
        summary="Comment on a task.",
    ),
)


def default_registry() -> OperationRegistry:
    """A fresh registry holding the default operation table."""
    return OperationRegistry(OPERATIONS)
