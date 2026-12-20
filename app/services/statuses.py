"""Status service: project board columns, ordering and the one-default invariants.

Statuses are project-scoped and order by ``position_key``. Creation appends;
PATCH reorders by anchoring to a neighbouring status id, so a single-row write
moves a column. A project always keeps at least one status and exactly one
default: deleting the last status is 409 ``last_status``, and deleting the
default promotes the lowest-position survivor. Deleting a status that still
owns a task -- including a soft-deleted task, which keeps its ``status_id``
because the FK has no cascade -- is 409 ``status_in_use``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.activity import record_activity
from app.errors import AppError, conflict, not_found, validation_error
from app.models import ActivityEvent as ActivityEventRow
from app.models import Task, TaskStatus, User
from app.ordering import initial_key, key_between
from app.schemas.common import Items
from app.schemas.statuses import StatusCreate, StatusPatch, StatusRead, status_read
from app.services.anchors import (
    BOTH_ANCHORS_ONE_NONE,
    EQUAL_ANCHORS,
    UNKNOWN_ANCHOR,
    AnchorError,
    position_key_between,
)
from app.services.authz import require_project_role
from app.services.pagination import paginate
from app.services.task_status import sync_category_completed_at


async def ordered_statuses(
    db: AsyncSession, project_id: int, *, for_update: bool = False
) -> list[TaskStatus]:
    """The project's statuses in board order, optionally row-locked.

    Locking the whole collection serialises concurrent default switches and
    appends (see create_status/update_status), not just the touched row.
    """
    stmt = (
        select(TaskStatus)
        .where(TaskStatus.project_id == project_id)
        .order_by(TaskStatus.position_key, TaskStatus.id)
    )
    if for_update:
        stmt = stmt.with_for_update()
    return list((await db.scalars(stmt)).all())


async def list_statuses(
    db: AsyncSession,
    user: User,
    project_id: int,
    *,
    limit: int | None = None,
    offset: int = 0,
) -> Items[StatusRead]:
    """List a project's statuses in board order (any member, including viewer)."""
    project, _ = await require_project_role(db, user, project_id, "viewer")
    stmt = paginate(
        select(TaskStatus)
        .where(TaskStatus.project_id == project.id)
        .order_by(TaskStatus.position_key, TaskStatus.id),
        limit=limit,
        offset=offset,
    )
    statuses = list((await db.scalars(stmt)).all())
    return Items(items=[status_read(status) for status in statuses])


async def create_status(
    db: AsyncSession, user: User, project_id: int, payload: StatusCreate
) -> StatusRead:
    """Append a status to the board (project admin+)."""
    project, _ = await require_project_role(db, user, project_id, "admin")
    # Lock the whole collection before clearing defaults / inserting, so
    # concurrent creates serialise instead of both reading "no default
    # cleared yet" and committing two defaults.
    statuses = await ordered_statuses(db, project.id, for_update=True)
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
    await db.flush()
    row = await record_activity(
        db,
        workspace_id=project.workspace_id,
        project_id=project.id,
        task_id=None,
        actor_id=user.id,
        verb="status.created",
        changes={
            "status_id": status.id,
            "name": status.name,
            "category": status.category,
        },
    )
    await db.commit()
    from app.services.tasks.activity import publish_activity_row

    await publish_activity_row(db, row)
    return status_read(status)


async def update_status(
    db: AsyncSession, user: User, project_id: int, status_id: int, payload: StatusPatch
) -> StatusRead:
    """Rename/recolour/recategorise or reorder a status (project admin+)."""
    project, _ = await require_project_role(db, user, project_id, "admin")
    status = await db.get(TaskStatus, status_id)
    if status is None or status.project_id != project.id:
        raise not_found("Status")
    previous_category = status.category
    recurrence_rows: list[ActivityEventRow] = []
    before = {
        "position_key": status.position_key,
        "name": status.name,
        "category": status.category,
        "color": status.color,
        "wip_limit": status.wip_limit,
        "is_default": status.is_default,
    }

    data = payload.model_dump(exclude_unset=True)
    if "after_status_id" in data or "before_status_id" in data:
        others = [row for row in await ordered_statuses(db, project.id) if row.id != status.id]
        status.position_key = resolve_position_key(others, data)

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
        # The completion stamp follows the category in the same transaction;
        # task_status owns the rule for the whole column.
        if data["category"] != previous_category:
            await sync_category_completed_at(
                db,
                status_id=status.id,
                previous_category=previous_category,
                new_category=data["category"],
            )
            if previous_category != "done" and data["category"] == "done":
                # Local imports break the services <-> tasks-package cycle:
                # importing app.services.tasks materializes its __init__,
                # which imports recurrence materialization back.
                from app.services.tasks.activity import publish_activity_row
                from app.services.tasks.materialize import _materialize_status_recurrences

                recurrence_rows = await _materialize_status_recurrences(
                    db, user, status_id=status.id
                )
    if "color" in data:
        status.color = data["color"]
    if "wip_limit" in data:
        status.wip_limit = data["wip_limit"]
    if "is_default" in data and data["is_default"] is not None:
        if data["is_default"]:
            # Lock the collection before bulk-clearing so a concurrent
            # default-switch cannot interleave between read and clear.
            await ordered_statuses(db, project.id, for_update=True)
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
    after = {
        "position_key": status.position_key,
        "name": status.name,
        "category": status.category,
        "color": status.color,
        "wip_limit": status.wip_limit,
        "is_default": status.is_default,
    }
    changed = {key: value for key, value in after.items() if value != before[key]}
    row = None
    if changed:
        # A no-op PATCH is not an event: webhook subscribers should only see
        # real status changes (including a reorder or default switch).
        row = await record_activity(
            db,
            workspace_id=project.workspace_id,
            project_id=project.id,
            task_id=None,
            actor_id=user.id,
            verb="status.updated",
            changes={"status_id": status.id, **changed},
        )
    await db.commit()
    # Local import breaks the services <-> tasks-package cycle (see the
    # category-change branch above).
    from app.services.tasks.activity import publish_activity_row

    if row is not None:
        await publish_activity_row(db, row)
    for recurrence_row in recurrence_rows:
        await publish_activity_row(db, recurrence_row)
    return status_read(status)


async def delete_status(db: AsyncSession, user: User, project_id: int, status_id: int) -> None:
    """Delete a status (project admin+); last/default/in-use invariants apply."""
    project, _ = await require_project_role(db, user, project_id, "admin")
    statuses = await ordered_statuses(db, project.id, for_update=True)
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
    row = await record_activity(
        db,
        workspace_id=project.workspace_id,
        project_id=project.id,
        task_id=None,
        actor_id=user.id,
        verb="status.deleted",
        changes={"status_id": status.id, "name": status.name},
    )
    await db.delete(status)
    if was_default:
        survivor = next(row for row in statuses if row.id != status.id)
        survivor.is_default = True
    await db.commit()
    from app.services.tasks.activity import publish_activity_row

    await publish_activity_row(db, row)
    return None


def resolve_position_key(others: Sequence[TaskStatus], data: Mapping[str, object]) -> str:
    """Compute the new key from the ``after``/``before`` anchors in *data*.

    *others* is the project's other statuses in board order. The presence of
    each anchor key matters: an explicit ``None`` means head/tail, and
    supplying both keys with a ``None`` value (or equal ids) is ambiguous.
    """
    try:
        return position_key_between(
            others,
            data,
            after_field="after_status_id",
            before_field="before_status_id",
            id_of=lambda status: status.id,
            key_of=lambda status: status.position_key,
        )
    except AnchorError as error:
        raise _position_error(error) from None


def _position_error(error: AnchorError) -> AppError:
    """Translate a shared anchor failure into this API's error envelope."""
    if error.reason == BOTH_ANCHORS_ONE_NONE:
        return validation_error(
            "invalid_position",
            "Position is ambiguous.",
            "position",
            "Provide both anchors (between) or exactly one (head/tail).",
        )
    if error.reason == EQUAL_ANCHORS:
        return validation_error(
            "invalid_position",
            "Position is ambiguous.",
            "position",
            "The before and after anchors must be different statuses.",
        )
    if error.reason == UNKNOWN_ANCHOR:
        return validation_error(
            "invalid_position",
            "The anchor status does not exist in this project.",
            error.field,
            "Use a status id from the same project.",
        )
    return validation_error(
        "invalid_position",
        "The anchors are in the wrong order.",
        "position",
        "after_status_id must currently sit before before_status_id.",
    )
