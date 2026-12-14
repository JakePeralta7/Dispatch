"""Project statuses (the board columns in v1).

Statuses are project-scoped and order by ``position_key``. Creation appends;
PATCH reorders by anchoring to a neighbouring status id, so a single-row write
moves a column. A project always keeps at least one status and exactly one
default: deleting the last status is 409 ``last_status``, and deleting the
default promotes the lowest-position survivor. Deleting a status that still
owns a task — including a soft-deleted task, which keeps its ``status_id``
because the FK has no cascade — is 409 ``status_in_use``.
"""

from __future__ import annotations

from fastapi import APIRouter, Response
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import Caller, DbSession
from app.api.errors import conflict, not_found, validation_error
from app.api.schemas.common import Items
from app.api.schemas.statuses import StatusCreate, StatusPatch, StatusRead, status_read
from app.models import Task, TaskStatus, utcnow
from app.ordering import initial_key, key_between
from app.services.authz import require_project_role

router = APIRouter(tags=["statuses"])


async def _ordered_statuses(
    db: AsyncSession, project_id: int, *, for_update: bool = False
) -> list[TaskStatus]:
    stmt = (
        select(TaskStatus)
        .where(TaskStatus.project_id == project_id)
        .order_by(TaskStatus.position_key)
    )
    if for_update:
        stmt = stmt.with_for_update()
    return list((await db.scalars(stmt)).all())


@router.get("/projects/{project_id}/statuses", response_model=Items[StatusRead])
async def list_statuses(project_id: int, db: DbSession, current: Caller) -> Items[StatusRead]:
    """List a project's statuses in board order (any member, including viewer)."""
    project, _ = await require_project_role(db, current.user, project_id, "viewer")
    statuses = await _ordered_statuses(db, project.id)
    return Items(items=[status_read(status) for status in statuses])


@router.post(
    "/projects/{project_id}/statuses",
    response_model=StatusRead,
    status_code=201,
)
async def create_status(
    project_id: int, payload: StatusCreate, db: DbSession, current: Caller
) -> StatusRead:
    """Append a status to the board (project admin+)."""
    project, _ = await require_project_role(db, current.user, project_id, "admin")
    # Lock the whole collection before clearing defaults / inserting, so
    # concurrent creates serialise instead of both reading "no default
    # cleared yet" and committing two defaults.
    statuses = await _ordered_statuses(db, project.id, for_update=True)
    if payload.is_default:
        await db.execute(
            update(TaskStatus).where(TaskStatus.project_id == project.id).values(is_default=False)
        )
    position_key = key_between(statuses[-1].position_key, None) if statuses else initial_key()
    status = TaskStatus(
        project_id=project.id,
        name=payload.name,
        category=payload.category,
        color=payload.color,
        wip_limit=payload.wip_limit,
        is_default=payload.is_default or not statuses,
        position_key=position_key,
    )
    db.add(status)
    await db.commit()
    return status_read(status)


@router.patch(
    "/projects/{project_id}/statuses/{status_id}",
    response_model=StatusRead,
)
async def update_status(
    project_id: int,
    status_id: int,
    payload: StatusPatch,
    db: DbSession,
    current: Caller,
) -> StatusRead:
    """Rename/recolour/recategorise or reorder a status (project admin+)."""
    project, _ = await require_project_role(db, current.user, project_id, "admin")
    status = await db.get(TaskStatus, status_id)
    if status is None or status.project_id != project.id:
        raise not_found("Status")
    previous_category = status.category

    data = payload.model_dump(exclude_unset=True)
    if "after_status_id" in data or "before_status_id" in data:
        if "after_status_id" in data and "before_status_id" in data:
            if data["after_status_id"] is None or data["before_status_id"] is None:
                raise validation_error(
                    "invalid_position",
                    "Position is ambiguous.",
                    "position",
                    "Provide both anchors (between) or exactly one (head/tail).",
                )
            if data["after_status_id"] == data["before_status_id"]:
                raise validation_error(
                    "invalid_position",
                    "Position is ambiguous.",
                    "position",
                    "The before and after anchors must be different statuses.",
                )
        others = [row for row in await _ordered_statuses(db, project.id) if row.id != status.id]
        status.position_key = _position_key(others, data)

    if "name" in data:
        if data["name"] is None:
            raise validation_error(
                "validation_error", "Request validation failed.", "name", "Input should be a string"
            )
        status.name = data["name"]
    if "category" in data:
        if data["category"] is None:
            raise validation_error(
                "validation_error",
                "Request validation failed.",
                "category",
                "Input should be a string",
            )
        status.category = data["category"]
        # Keep completed_at in sync with the category in the same
        # transaction: entering done stamps unstamped live tasks (incl.
        # subtasks, which share the status), leaving done clears stamps.
        if data["category"] != previous_category:
            if data["category"] == "done":
                await db.execute(
                    update(Task)
                    .where(
                        Task.status_id == status.id,
                        Task.deleted_at.is_(None),
                        Task.completed_at.is_(None),
                    )
                    .values(completed_at=utcnow())
                    .execution_options(synchronize_session=False)
                )
            elif previous_category == "done":
                await db.execute(
                    update(Task)
                    .where(
                        Task.status_id == status.id,
                        Task.deleted_at.is_(None),
                        Task.completed_at.is_not(None),
                    )
                    .values(completed_at=None)
                    .execution_options(synchronize_session=False)
                )
    if "color" in data:
        status.color = data["color"]
    if "wip_limit" in data:
        status.wip_limit = data["wip_limit"]
    if "is_default" in data and data["is_default"] is not None:
        if data["is_default"]:
            # Lock the collection before bulk-clearing so a concurrent
            # default-switch cannot interleave between read and clear.
            await _ordered_statuses(db, project.id, for_update=True)
            await db.execute(
                update(TaskStatus)
                .where(TaskStatus.project_id == project.id, TaskStatus.id != status.id)
                .values(is_default=False)
            )
        elif status.is_default:
            raise validation_error(
                "default_required",
                "A project must keep a default status.",
                "is_default",
                "Make another status the default instead.",
            )
        status.is_default = bool(data["is_default"])
    await db.commit()
    return status_read(status)


def _position_key(others: list[TaskStatus], data: dict[str, object]) -> str:
    """Compute the new key from the ``after``/``before`` anchors in *data*."""
    if "after_status_id" in data and "before_status_id" in data:
        after = _anchor_status(others, data["after_status_id"], "after_status_id")
        before = _anchor_status(others, data["before_status_id"], "before_status_id")
        if others.index(after) >= others.index(before):
            raise validation_error(
                "invalid_position",
                "The anchors are in the wrong order.",
                "position",
                "after_status_id must currently sit before before_status_id.",
            )
        return key_between(after.position_key, before.position_key)

    if "after_status_id" in data:
        anchor_id = data["after_status_id"]
        if anchor_id is None:
            return key_between(None, others[0].position_key if others else None)
        anchor = _anchor_status(others, anchor_id, "after_status_id")
        index = others.index(anchor)
        following = others[index + 1].position_key if index + 1 < len(others) else None
        return key_between(anchor.position_key, following)

    anchor_id = data["before_status_id"]
    if anchor_id is None:
        return key_between(others[-1].position_key if others else None, None)
    anchor = _anchor_status(others, anchor_id, "before_status_id")
    index = others.index(anchor)
    previous = others[index - 1].position_key if index > 0 else None
    return key_between(previous, anchor.position_key)


def _anchor_status(others: list[TaskStatus], anchor_id: object, field: str) -> TaskStatus:
    anchor = next((row for row in others if row.id == anchor_id), None)
    if anchor is None:
        raise validation_error(
            "invalid_position",
            "The anchor status does not exist in this project.",
            field,
            "Use a status id from the same project.",
        )
    return anchor


@router.delete("/projects/{project_id}/statuses/{status_id}", status_code=204)
async def delete_status(
    project_id: int, status_id: int, db: DbSession, current: Caller
) -> Response:
    """Delete a status (project admin+); last/default/in-use invariants apply."""
    project, _ = await require_project_role(db, current.user, project_id, "admin")
    statuses = await _ordered_statuses(db, project.id, for_update=True)
    status = next((row for row in statuses if row.id == status_id), None)
    if status is None:
        raise not_found("Status")
    if len(statuses) <= 1:
        raise conflict("last_status", "A project must keep at least one status.")
    in_use = await db.scalar(select(Task.id).where(Task.status_id == status.id).limit(1))
    if in_use is not None:
        # Soft-deleted tasks still reference their status (the FK has no
        # cascade), so they pin it too rather than silently rewriting history.
        raise conflict(
            "status_in_use",
            "This status still owns tasks, including deleted ones; "
            "move them to another status first.",
        )
    was_default = status.is_default
    await db.delete(status)
    if was_default:
        survivor = next(row for row in statuses if row.id != status.id)
        survivor.is_default = True
    await db.commit()
    return Response(status_code=204)
