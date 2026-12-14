"""Task HTTP routes: request/response translation over the task service.

All SQL, authorization and activity logic lives in
app.services.tasks; the handlers below only adapt FastAPI
parameters to service calls and shape 204 responses. Route paths,
response models and query defaults are unchanged from the pre-extraction
router (OpenAPI parity is pinned by pnpm check:api).
"""

from __future__ import annotations

from fastapi import APIRouter, Query, Response

from app.api.deps import Caller, DbSession
from app.api.schemas.common import Items
from app.api.schemas.tasks import (
    ActivityRead,
    BoardColumnsRead,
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
from app.services.tasks import not_orphan_condition as _not_orphan_condition
from app.services.tasks import publish_activity_row as _publish
from app.services.tasks import resolve_task as _resolve_task

__all__ = [
    "router",
    "_not_orphan_condition",
    "_publish",
    "_resolve_task",
]

router = APIRouter(tags=["tasks"])


@router.post("/projects/{project_id}/tasks", response_model=TaskRead, status_code=201)
async def create_task(
    project_id: int, payload: TaskCreate, db: DbSession, current: Caller
) -> TaskRead:
    """Create a task (member+); number allocated under the sequence row lock."""
    return await task_service.create_task(db, current.user, project_id=project_id, payload=payload)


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
    limit: int = Query(default=100, ge=1),
    offset: int = Query(default=0, ge=0),
) -> Items[TaskRead]:
    """List project tasks (viewer+), ordered by (status position, position key)."""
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
        limit=limit,
        offset=offset,
    )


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
    """Link two tasks in one project (member+); cycles allowed in v1."""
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
