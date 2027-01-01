"""Task HTTP routes: request/response translation over the task service.

All SQL, authorization and activity logic lives in
app.services.tasks; the handlers below only adapt FastAPI
parameters to service calls and shape 204 responses. Route paths,
response models and query defaults are unchanged from the pre-extraction
router (OpenAPI parity is pinned by pnpm check:api).
"""

from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Header, Query, Response

from app.api.deps import Caller, DbSession
from app.schemas.common import Items
from app.schemas.custom_fields import TaskFieldQuery
from app.schemas.tasks import (
    ActivityRead,
    BoardColumnsRead,
    BulkTaskOperation,
    BulkTaskResult,
    RelationCreate,
    RelationRead,
    TagCreate,
    TagRead,
    TaskCreate,
    TaskDetailRead,
    TaskKeyRead,
    TaskMove,
    TaskPatch,
    TaskRead,
)
from app.services import tasks as task_service
from app.vocabularies import ApprovalState, TaskPriority

__all__ = ["router"]

router = APIRouter(tags=["tasks"])


@router.post(
    "/projects/{project_id}/tasks",
    response_model=TaskRead,
    status_code=201,
    responses={
        201: {
            "description": (
                "The task was created, or -- when Idempotency-Key was supplied and "
                "already completed -- the stored response for that key is replayed."
            ),
            "headers": {
                "Idempotency-Replayed": {
                    "description": (
                        "`true` when this response replays the stored result of an "
                        "earlier request with the same Idempotency-Key."
                    ),
                    "schema": {"type": "string", "enum": ["true"]},
                }
            },
        },
        400: {
            "description": (
                "The Idempotency-Key is malformed: empty, whitespace-only or longer "
                "than 255 characters (`idempotency_key_invalid`)."
            )
        },
        409: {
            "description": (
                "A request with this Idempotency-Key is still in progress; retry "
                "later (`idempotency_in_progress`)."
            )
        },
        422: {
            "description": (
                "Request validation failed, or the Idempotency-Key was already used "
                "with a different request body (`idempotency_key_reused`)."
            )
        },
    },
)
async def create_task(
    project_id: int,
    payload: TaskCreate,
    db: DbSession,
    current: Caller,
    response: Response,
    idempotency_key: Annotated[
        str | None,
        Header(
            alias="Idempotency-Key",
            description=(
                "Optional client-generated key (1-255 characters) making this create "
                "replayable: retries with the same key and body return the original "
                "result instead of creating a duplicate task. Scoped per caller and "
                "project; retained for 7 days."
            ),
        ),
    ] = None,
) -> TaskRead:
    """Create a task (member+); number allocated under the sequence row lock."""
    outcome = await task_service.create_task_idempotent(
        db,
        current.user,
        project_id=project_id,
        payload=payload,
        idempotency_key=idempotency_key,
    )
    if outcome.replayed:
        response.headers["Idempotency-Replayed"] = "true"
    response.status_code = outcome.status_code
    return outcome.task


@router.get("/projects/{project_id}/tasks", response_model=Items[TaskRead])
async def list_tasks(
    project_id: int,
    db: DbSession,
    current: Caller,
    status_id: list[int] | None = Query(default=None),
    status_category: str | None = None,
    assignee_id: str | None = None,
    parent_task_id: str | None = None,
    due: str | None = None,
    tag_id: list[int] | None = Query(default=None),
    q: str | None = None,
    priority: list[TaskPriority] | None = Query(default=None),
    due_before: date | None = None,
    due_after: date | None = None,
    start_before: date | None = None,
    start_after: date | None = None,
    created_by: str | None = None,
    watcher: str | None = None,
    completed: bool | None = None,
    is_milestone: bool | None = None,
    approval_state: list[ApprovalState] | None = Query(default=None),
    approver_id: str | None = None,
    sort: str | None = None,
    group_by: str | None = None,
    field_query: Annotated[TaskFieldQuery, Query()] = TaskFieldQuery(),
    limit: int = Query(default=100, ge=1),
    offset: int = Query(default=0, ge=0),
) -> Items[TaskRead]:
    """List project tasks (viewer+), filtered and optionally sorted server-side.

    Repeatable ``priority`` (any-of), inclusive ``due_before/after`` and
    ``start_before/after`` date bounds, ``created_by``/``watcher`` (id or
    ``me``), ``completed``, ``is_milestone`` and ``sort=field:direction`` with
    a stable task-id tiebreak. Custom-field filters pair ``custom_field_id`` with
    ``custom_field_value``, ``custom_field_empty`` matches missing values and
    ``custom_sort=<field_id>:asc|desc`` orders by one field. ``group_by``
    (status, assignee, priority, due_date or field:<id>) keeps each group's
    rows contiguous before the sort; the response shape is unchanged. The
    default order is unchanged.
    """
    return await task_service.list_tasks(
        db,
        current.user,
        project_id=project_id,
        status_id=status_id,
        status_category=status_category,
        assignee_id=assignee_id,
        parent_task_id=parent_task_id,
        due=due,
        tag_id=tag_id,
        q=q,
        priority=list(priority) if priority else None,
        due_before=due_before,
        due_after=due_after,
        start_before=start_before,
        start_after=start_after,
        created_by=created_by,
        watcher=watcher,
        completed=completed,
        is_milestone=is_milestone,
        approval_state=list(approval_state) if approval_state else None,
        approver_id=approver_id,
        sort=sort,
        group_by=group_by,
        field_query=field_query,
        limit=limit,
        offset=offset,
    )


@router.get("/me/tasks", response_model=Items[TaskRead])
async def list_my_tasks(
    db: DbSession,
    current: Caller,
    status_category: str | None = None,
    due: str | None = None,
    q: str | None = None,
    limit: int = Query(default=100, ge=1),
    offset: int = Query(default=0, ge=0),
) -> Items[TaskRead]:
    """List tasks assigned to the current user across accessible projects.

    Returns only tasks the caller can see and that are assigned to them
    (primary or co-assignee). Supports basic mobile filters and stable paging.
    """
    return await task_service.list_my_tasks(
        db,
        current.user,
        status_category=status_category,
        due=due,
        q=q,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/projects/{project_id}/tasks/bulk",
    response_model=BulkTaskResult,
    # A bulk field set is a patch: unset members stay absent from the
    # response (undo descriptors included) instead of serializing as null,
    # which would mean "clear this field". The schema itself stays fully
    # typed for generated clients.
    response_model_exclude_unset=True,
)
async def bulk_task_operation(
    project_id: int, payload: BulkTaskOperation, db: DbSession, current: Caller
) -> BulkTaskResult:
    """Apply one operation to many tasks (member+) and answer per item.

    Items are independent savepoints: each result is success, conflict
    (version or state clash) or error (not found, validation, ...), and the
    response counts every outcome -- a partial result is never silent.
    expected_version is optional per item; when omitted the item applies
    last-write-wins. Successful items carry an undo descriptor. Items apply
    in payload order, so order-dependent requests (deleting a parent before
    its subtask, move anchors) see the earlier items' effects.
    """
    return await task_service.bulk_tasks(db, current.user, project_id, payload)


@router.get("/projects/{project_id}/tasks/key/{key}", response_model=TaskKeyRead)
async def get_task_by_key(project_id: int, key: str, db: DbSession, current: Caller) -> TaskKeyRead:
    """Resolve a rendered task key inside one project (viewer+).

    Invisible projects and missing, malformed, deleted or orphaned keys
    all return the same 404 task_not_found, so key existence never leaks
    across projects. Subtasks are included."""
    return await task_service.get_task_by_key(db, current.user, project_id=project_id, key=key)


@router.get(
    "/projects/{project_id}/boards/{board_id}/columns",
    response_model=BoardColumnsRead,
)
async def get_board_columns(
    project_id: int, board_id: int, db: DbSession, current: Caller
) -> BoardColumnsRead:
    """Board payload (viewer+): ordered statuses with top-level tasks and counts."""
    return await task_service.get_board_columns(
        db, current.user, project_id=project_id, board_id=board_id
    )


@router.get("/tasks/{task_id}", response_model=TaskDetailRead)
async def get_task(task_id: int, db: DbSession, current: Caller) -> TaskDetailRead:
    """Task detail (viewer+): subtasks, watchers, tags and resolved relations."""
    return await task_service.get_task(db, current.user, task_id=task_id)


@router.patch("/tasks/{task_id}", response_model=TaskRead)
async def update_task(task_id: int, payload: TaskPatch, db: DbSession, current: Caller) -> TaskRead:
    """Patch fields (member+); ``task.field_changed`` logs changed fields only."""
    return await task_service.update_task(db, current.user, task_id=task_id, payload=payload)


@router.post("/tasks/{task_id}/move", response_model=TaskRead)
async def move_task(task_id: int, payload: TaskMove, db: DbSession, current: Caller) -> TaskRead:
    """Drag endpoint (member+): row-lock, version check, server-side key."""
    return await task_service.move_task(db, current.user, task_id=task_id, payload=payload)


@router.delete("/tasks/{task_id}", status_code=204)
async def delete_task(task_id: int, db: DbSession, current: Caller) -> Response:
    """Soft-delete a task (member+). Subtasks are NOT cascade-deleted; see module rules."""
    await task_service.delete_task(db, current.user, task_id=task_id)
    return Response(status_code=204)


@router.post("/tasks/{task_id}/restore", response_model=TaskRead)
async def restore_task(task_id: int, db: DbSession, current: Caller) -> TaskRead:
    """Restore a soft-deleted task (member+); 409 when not deleted or parent deleted."""
    return await task_service.restore_task(db, current.user, task_id=task_id)


@router.post("/tasks/{task_id}/duplicate", response_model=TaskRead, status_code=201)
async def duplicate_task(task_id: int, db: DbSession, current: Caller) -> TaskRead:
    """Copy a task's fields (member+); comments/attachments/activity/subtasks excluded."""
    return await task_service.duplicate_task(db, current.user, task_id=task_id)


@router.get("/workspaces/{workspace_id}/tags", response_model=Items[TagRead])
async def list_tags(workspace_id: int, db: DbSession, current: Caller) -> Items[TagRead]:
    """List workspace tags (any workspace member, including viewer)."""
    return await task_service.list_tags(db, current.user, workspace_id=workspace_id)


@router.post("/workspaces/{workspace_id}/tags", response_model=TagRead, status_code=201)
async def create_tag(
    workspace_id: int, payload: TagCreate, db: DbSession, current: Caller
) -> TagRead:
    """Create a workspace tag (workspace member+)."""
    return await task_service.create_tag(
        db, current.user, workspace_id=workspace_id, payload=payload
    )


@router.put("/tasks/{task_id}/tags/{tag_id}", status_code=204)
async def attach_tag(task_id: int, tag_id: int, db: DbSession, current: Caller) -> Response:
    """Attach a workspace tag to a task (member+); idempotent."""
    await task_service.attach_tag(db, current.user, task_id=task_id, tag_id=tag_id)
    return Response(status_code=204)


@router.delete("/tasks/{task_id}/tags/{tag_id}", status_code=204)
async def detach_tag(task_id: int, tag_id: int, db: DbSession, current: Caller) -> Response:
    """Detach a tag from a task (member+); idempotent."""
    await task_service.detach_tag(db, current.user, task_id=task_id, tag_id=tag_id)
    return Response(status_code=204)


@router.put("/tasks/{task_id}/assignees/{user_id}", status_code=204)
async def add_task_assignee(task_id: int, user_id: int, db: DbSession, current: Caller) -> Response:
    """Add an assignee (member+); target needs project access. Idempotent.

    The first assignee becomes primary and mirrors `Task.assignee_id`. A real
    change bumps the task version so a concurrent PATCH conflicts instead of
    clobbering it."""
    await task_service.add_task_assignee(db, current.user, task_id=task_id, user_id=user_id)
    return Response(status_code=204)


@router.delete("/tasks/{task_id}/assignees/{user_id}", status_code=204)
async def remove_task_assignee(
    task_id: int, user_id: int, db: DbSession, current: Caller
) -> Response:
    """Remove an assignee (member+); idempotent. Removing the primary promotes
    the next assignee (lowest user id) or clears `assignee_id`."""
    await task_service.remove_task_assignee(db, current.user, task_id=task_id, user_id=user_id)
    return Response(status_code=204)


@router.post("/tasks/{task_id}/assignees/{user_id}/primary", status_code=204)
async def set_primary_assignee(
    task_id: int, user_id: int, db: DbSession, current: Caller
) -> Response:
    """Mark an existing assignee as primary (member+); idempotent.

    `Task.assignee_id` always mirrors the primary row."""
    await task_service.set_primary_assignee(db, current.user, task_id=task_id, user_id=user_id)
    return Response(status_code=204)


@router.put("/tasks/{task_id}/watchers/{user_id}", status_code=204)
async def add_watcher(task_id: int, user_id: int, db: DbSession, current: Caller) -> Response:
    """Watch a task (self or project admin+); target needs project access. Idempotent."""
    await task_service.add_watcher(db, current.user, task_id=task_id, user_id=user_id)
    return Response(status_code=204)


@router.delete("/tasks/{task_id}/watchers/{user_id}", status_code=204)
async def remove_watcher(task_id: int, user_id: int, db: DbSession, current: Caller) -> Response:
    """Unwatch a task (self or project admin+); idempotent."""
    await task_service.remove_watcher(db, current.user, task_id=task_id, user_id=user_id)
    return Response(status_code=204)


@router.post("/tasks/{task_id}/relations", response_model=RelationRead, status_code=201)
async def create_relation(
    task_id: int, payload: RelationCreate, db: DbSession, current: Caller
) -> RelationRead:
    """Link two tasks in one project (member+).

    ``blocks`` is a finish-to-start dependency: it rejects a cycle (409
    ``dependency_cycle``) and cross-project targets (uniform 422)."""
    return await task_service.create_relation(db, current.user, task_id=task_id, payload=payload)


@router.delete("/tasks/{task_id}/relations/{relation_id}", status_code=204)
async def delete_relation(
    task_id: int, relation_id: int, db: DbSession, current: Caller
) -> Response:
    """Remove a relation touching this task (member+)."""
    await task_service.delete_relation(db, current.user, task_id=task_id, relation_id=relation_id)
    return Response(status_code=204)


@router.get("/tasks/{task_id}/activity", response_model=Items[ActivityRead])
async def list_task_activity(
    task_id: int,
    db: DbSession,
    current: Caller,
    after_id: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1),
) -> Items[ActivityRead]:
    """Activity for one task (viewer+), id ascending (the resync cursor order)."""
    return await task_service.list_task_activity(
        db, current.user, task_id=task_id, after_id=after_id, limit=limit
    )


@router.get("/projects/{project_id}/activity", response_model=Items[ActivityRead])
async def list_project_activity(
    project_id: int,
    db: DbSession,
    current: Caller,
    after_id: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1),
) -> Items[ActivityRead]:
    """Project activity cursor (viewer+): entries with id > ``after_id``, ascending."""
    return await task_service.list_project_activity(
        db, current.user, project_id=project_id, after_id=after_id, limit=limit
    )
