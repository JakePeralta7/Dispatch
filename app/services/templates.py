"""Template service: snapshot a project, manage the libraries, instantiate.

Project templates are self-contained JSON snapshots (app.schemas.templates)
stored per workspace. Saving reads a visible project (member+) and records
statuses, boards, custom-field definitions and enablement, tasks with date
offsets relative to the earliest source date, subtasks, tags and relations.

Instantiation creates a fresh project (unique slug and key prefix), restores
the snapshot in order, shifts every date offset from the requested start date
(optionally counting business days only), and resolves assignees under an
explicit policy. Task templates are flat reusable definitions applied to one
project through the normal task engine.

Visibility follows the project-private rule: unknown or foreign templates are
404; a visible library row with an insufficient role is 403.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, cast

from pydantic import ValidationError
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import AppError, conflict, forbidden, not_found, validation_error
from app.models import (
    Board,
    CustomField,
    Project,
    ProjectCustomField,
    ProjectMember,
    ProjectTaskSequence,
    ProjectTemplate,
    Tag,
    Task,
    TaskAssignee,
    TaskRelation,
    TaskStatus,
    TaskTag,
    TaskTemplate,
    TemplateInstantiation,
    User,
    Workspace,
    WorkspaceMember,
    utcnow,
)
from app.models.workspace import KEY_PREFIX_PATTERN
from app.ordering import initial_key, key_between
from app.schemas.common import Items
from app.schemas.export import ImportMessage
from app.schemas.projects import project_read
from app.schemas.tasks import TaskCreate
from app.schemas.templates import (
    TEMPLATE_FORMAT_MAJOR,
    AssigneePolicy,
    ProjectTemplateCreate,
    ProjectTemplateDetailRead,
    ProjectTemplateInstantiate,
    ProjectTemplateInstantiateRead,
    ProjectTemplatePatch,
    ProjectTemplateRead,
    ProjectTemplateSnapshot,
    TaskTemplateCreate,
    TaskTemplateInstantiate,
    TaskTemplateInstantiateRead,
    TaskTemplatePatch,
    TaskTemplateRead,
    TaskTemplateSubtask,
    TemplateAssignee,
    TemplateBoard,
    TemplateField,
    TemplateFieldOption,
    TemplateInstantiateCounts,
    TemplateRelation,
    TemplateStatus,
    TemplateTask,
)
from app.services.authz import (
    GUEST_ROLE,
    effective_project_role,
    get_accessible_project,
    get_project,
    has_role,
    require_project_role,
    require_workspace_role,
    visible_project_ids,
)
from app.services.custom_fields import enabled_fields, parse_value
from app.services.pagination import paginate
from app.services.project_import import _unique_key_prefix
from app.services.slugs import slugify, unique_project_slug
from app.services.tasks import not_orphan_condition
from app.services.tasks.activity import publish_activity_row
from app.services.tasks.mutations import _create_task_flush
from app.services.tasks.reads import _build_read
from app.vocabularies import StatusCategory

#: Item caps for one snapshot: a template is a curated starting point, not a
#: second archive channel, so they are far below the import caps.
MAX_TEMPLATE_TASKS = 500
MAX_TEMPLATE_STATUSES = 100
MAX_TEMPLATE_BOARDS = 100
MAX_TEMPLATE_FIELDS = 100
MAX_TEMPLATE_TAGS = 500
MAX_TEMPLATE_RELATIONS = 5_000
MAX_TEMPLATE_SUBTASKS = 50

#: Per-workspace library cap.
MAX_TEMPLATES_PER_WORKSPACE = 200

_IDEMPOTENCY_KEY_MAX_LENGTH = 255
_IDEMPOTENCY_TTL = timedelta(days=7)
_IDEMPOTENCY_IN_PROGRESS_STATUS = 0
_IDEMPOTENCY_CLAIM_LOCK_TIMEOUT_MS = 100

_PROJECT_INSTANTIATE_ENDPOINT = (
    "POST /api/v1/workspaces/{workspace_id}/project-templates/{template_id}/instantiate"
)
_TASK_INSTANTIATE_ENDPOINT = (
    "POST /api/v1/projects/{project_id}/task-templates/{template_id}/instantiate"
)


# --- small shared helpers ----------------------------------------------------


def _sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def shift_date(base: date, offset: int, *, skip_weekends: bool = False) -> date:
    """Shift *base* by *offset* days, optionally counting business days only.

    Calendar mode is plain date arithmetic. Weekend-skipping counts Mon-Fri
    days in the direction of the offset: the base date is never counted, and
    Saturday/Sunday are passed over. Dates carry no time or timezone, so DST
    cannot change the result; month and leap-year boundaries follow the
    calendar.
    """
    if not skip_weekends:
        return base + timedelta(days=offset)
    if offset == 0:
        return base
    step = 1 if offset > 0 else -1
    remaining = abs(offset)
    current = base
    while remaining:
        current += timedelta(days=step)
        if current.weekday() < 5:
            remaining -= 1
    return current


def _parse_snapshot(raw: dict[str, object]) -> ProjectTemplateSnapshot:
    # Check the version before validating the rest: a newer-major snapshot may
    # have a changed shape and must report "unsupported", not "corrupt".
    raw_version = raw.get("format_version")
    if isinstance(raw_version, str):
        major = raw_version.split(".", 1)[0]
        if major.isdigit() and int(major) > TEMPLATE_FORMAT_MAJOR:
            raise AppError(
                "template_unsupported",
                f"Template format {raw_version} is newer than this Dispatch supports.",
                409,
            )
    try:
        return ProjectTemplateSnapshot.model_validate(raw)
    except ValidationError:
        raise AppError(
            "template_corrupt",
            "This template's snapshot is invalid; re-save it from a project.",
            409,
        ) from None


def _counts_from_raw(raw: dict[str, object]) -> dict[str, int]:
    """Cheap counts for list rows: read the stored lists without validating.

    The list endpoint must not pay a full Pydantic validation of every
    snapshot (up to 200 templates x 500 tasks); a corrupt row then shows zero
    counts instead of failing the whole listing, and its detail endpoint
    still reports template_corrupt.
    """
    tasks = raw.get("tasks")
    task_rows = tasks if isinstance(tasks, list) else []
    subtasks = sum(
        1 for task in task_rows if isinstance(task, dict) and task.get("parent_ref") is not None
    )

    def size(key: str) -> int:
        value = raw.get(key)
        return len(value) if isinstance(value, list) else 0

    return {
        "status_count": size("statuses"),
        "board_count": size("boards"),
        "field_count": size("fields"),
        "task_count": len(task_rows) - subtasks,
        "subtask_count": subtasks,
        "relation_count": size("relations"),
    }


def _project_template_read(row: ProjectTemplate) -> ProjectTemplateRead:
    return ProjectTemplateRead(
        id=row.id,
        workspace_id=row.workspace_id,
        source_project_id=row.source_project_id,
        name=row.name,
        description=row.description,
        is_archived=row.is_archived,
        created_by_id=row.created_by_id,
        created_at=row.created_at,
        updated_at=row.updated_at,
        **_counts_from_raw(row.snapshot),
    )


def _task_template_read(row: TaskTemplate) -> TaskTemplateRead:
    subtasks: list[TaskTemplateSubtask] = []
    for item in row.subtasks or []:
        try:
            subtasks.append(TaskTemplateSubtask.model_validate(item))
        except ValidationError:  # pragma: no cover - written by us
            continue
    return TaskTemplateRead(
        id=row.id,
        workspace_id=row.workspace_id,
        name=row.name,
        description=row.description,
        title=row.title,
        description_json=row.description_json,
        priority=cast(Any, row.priority),
        estimate=row.estimate,
        status_name=row.status_name,
        custom_fields=row.custom_fields,
        tag_names=[str(name) for name in (row.tag_names or [])],
        subtasks=subtasks,
        is_archived=row.is_archived,
        created_by_id=row.created_by_id,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


# --- snapshot a project ------------------------------------------------------


def _anchor_date(tasks: list[Task]) -> date | None:
    dates = [value for task in tasks for value in (task.start_date, task.due_date) if value]
    return min(dates) if dates else None


def _offset(anchor: date | None, value: date | None) -> int | None:
    if anchor is None or value is None:
        return None
    return (value - anchor).days


async def build_project_snapshot(db: AsyncSession, project: Project) -> ProjectTemplateSnapshot:
    """Snapshot one project into the self-contained template document."""
    statuses = list(
        (
            await db.scalars(
                select(TaskStatus)
                .where(TaskStatus.project_id == project.id)
                .order_by(TaskStatus.position_key, TaskStatus.id)
            )
        ).all()
    )
    boards = list(
        (
            await db.scalars(
                select(Board)
                .where(Board.project_id == project.id)
                .order_by(Board.is_default.desc(), Board.created_at, Board.id)
            )
        ).all()
    )
    fields = await enabled_fields(db, project.id)
    tasks = list(
        (
            await db.scalars(
                select(Task)
                .join(TaskStatus, TaskStatus.id == Task.status_id)
                .where(
                    Task.project_id == project.id,
                    Task.deleted_at.is_(None),
                    not_orphan_condition(),
                )
                .order_by(TaskStatus.position_key, Task.position_key, Task.id)
                .limit(MAX_TEMPLATE_TASKS + 1)
            )
        ).all()
    )
    if len(tasks) > MAX_TEMPLATE_TASKS:
        raise validation_error(
            "template_too_large",
            "This project is too large to save as a template.",
            "project_id",
            f"At most {MAX_TEMPLATE_TASKS} tasks are supported.",
        )
    if len(statuses) > MAX_TEMPLATE_STATUSES or len(boards) > MAX_TEMPLATE_BOARDS:
        raise validation_error(
            "template_too_large",
            "This project is too large to save as a template.",
            "project_id",
            "Too many statuses or boards.",
        )
    if len(fields) > MAX_TEMPLATE_FIELDS:
        raise validation_error(
            "template_too_large",
            "This project is too large to save as a template.",
            "project_id",
            f"At most {MAX_TEMPLATE_FIELDS} custom fields are supported.",
        )

    task_ids = [task.id for task in tasks]
    refs = {task.id: f"t{index + 1}" for index, task in enumerate(tasks)}
    status_by_id = {status.id: status for status in statuses}
    status_ref_by_id = {status.id: f"s{index + 1}" for index, status in enumerate(statuses)}
    board_by_id = {board.id: board for board in boards}
    board_ref_by_id = {board.id: f"b{index + 1}" for index, board in enumerate(boards)}
    field_name_by_id = {entry.field.id: entry.field.name for entry in fields}
    defined_field_names = set(field_name_by_id.values())

    tags_by_task: dict[int, list[str]] = {task_id: [] for task_id in task_ids}
    tag_colors: dict[str, str | None] = {}
    values_by_task: dict[int, dict[str, Any]] = {task_id: {} for task_id in task_ids}
    if task_ids:
        for task_id, tag_name, tag_color in (
            await db.execute(
                select(TaskTag.task_id, Tag.name, Tag.color)
                .join(Tag, Tag.id == TaskTag.tag_id)
                .where(TaskTag.task_id.in_(task_ids))
                .order_by(TaskTag.task_id, Tag.name)
            )
        ).all():
            tags_by_task[int(task_id)].append(str(tag_name))
            tag_colors.setdefault(str(tag_name), tag_color)
        from app.models import TaskCustomFieldValue

        for task_id, field_id, value in (
            await db.execute(
                select(
                    TaskCustomFieldValue.task_id,
                    TaskCustomFieldValue.field_id,
                    TaskCustomFieldValue.value_json,
                ).where(TaskCustomFieldValue.task_id.in_(task_ids))
            )
        ).all():
            field_name = field_name_by_id.get(int(field_id))
            if field_name is not None:
                values_by_task[int(task_id)][field_name] = value

    project_roles = {
        user_id: role
        for user_id, role in (
            await db.execute(
                select(ProjectMember.user_id, ProjectMember.role).where(
                    ProjectMember.project_id == project.id
                )
            )
        ).all()
    }

    # Co-assignees snapshot next to the primary assignee (the legacy
    # assignee_id column stays the primary for old readers). The role is
    # informational: instantiation re-checks access on the target project.
    primary_by_task = {task.id: task.assignee_id for task in tasks}
    co_assignees_by_task: dict[int, list[TemplateAssignee]] = {task_id: [] for task_id in task_ids}
    if task_ids:
        assignee_rows = (
            await db.execute(
                select(TaskAssignee.user_id, TaskAssignee.task_id)
                .where(TaskAssignee.task_id.in_(task_ids))
                .order_by(TaskAssignee.task_id, TaskAssignee.user_id)
            )
        ).all()
        for user_id, task_id in assignee_rows:
            if int(user_id) == primary_by_task.get(int(task_id)):
                continue
            co_assignees_by_task[int(task_id)].append(
                TemplateAssignee(
                    user_id=int(user_id),
                    role=cast(Any, project_roles.get(int(user_id))),
                )
            )

    anchor = _anchor_date(tasks)
    task_snapshots: list[TemplateTask] = []
    position_per_status: dict[int, int] = {}
    for task in tasks:
        status = status_by_id[task.status_id]
        position = position_per_status.get(status.id, 0)
        position_per_status[status.id] = position + 1
        assignee = None
        if task.assignee_id is not None:
            assignee = TemplateAssignee(
                user_id=task.assignee_id,
                role=cast(Any, project_roles.get(task.assignee_id)),
            )
        task_snapshots.append(
            TemplateTask(
                ref=refs[task.id],
                title=task.title,
                description_json=task.description_json,
                priority=cast(Any, task.priority),
                status=status.name,
                status_ref=status_ref_by_id.get(status.id),
                board=(
                    board_by_id[task.board_id].name
                    if task.board_id is not None and task.board_id in board_by_id
                    else None
                ),
                board_ref=(
                    board_ref_by_id.get(task.board_id) if task.board_id is not None else None
                ),
                parent_ref=(
                    refs.get(task.parent_task_id) if task.parent_task_id is not None else None
                ),
                start_offset=_offset(anchor, task.start_date),
                due_offset=_offset(anchor, task.due_date),
                estimate=task.estimate,
                assignee=assignee,
                co_assignees=co_assignees_by_task.get(task.id, []),
                tags=tags_by_task[task.id],
                custom_fields=values_by_task[task.id],
                legacy_custom_fields={
                    str(key): value
                    for key, value in (task.custom_fields or {}).items()
                    if key not in defined_field_names
                },
                position=position,
            )
        )

    relations: list[TemplateRelation] = []
    seen_relations: set[tuple[str, str, str]] = set()
    if task_ids:
        rows = (
            await db.scalars(
                select(TaskRelation)
                .where(
                    TaskRelation.task_id.in_(task_ids),
                    TaskRelation.related_task_id.in_(task_ids),
                )
                .order_by(TaskRelation.id)
            )
        ).all()
        for row in rows:
            task_ref = refs.get(row.task_id)
            other_ref = refs.get(row.related_task_id)
            if task_ref is None or other_ref is None:
                continue
            if row.relation == "blocks":
                key = (task_ref, other_ref, "blocks")
            else:
                low, high = sorted((task_ref, other_ref))
                key = (low, high, "related")
            if key in seen_relations:
                continue
            seen_relations.add(key)
            relations.append(
                TemplateRelation(task_ref=key[0], other_ref=key[1], relation=cast(Any, key[2]))
            )
    if len(relations) > MAX_TEMPLATE_RELATIONS:
        raise validation_error(
            "template_too_large",
            "This project is too large to save as a template.",
            "project_id",
            f"At most {MAX_TEMPLATE_RELATIONS} relations are supported.",
        )
    if len({tag for tags in tags_by_task.values() for tag in tags}) > MAX_TEMPLATE_TAGS:
        raise validation_error(
            "template_too_large",
            "This project is too large to save as a template.",
            "project_id",
            f"At most {MAX_TEMPLATE_TAGS} distinct tags are supported.",
        )

    return ProjectTemplateSnapshot(
        source_project_id=project.id,
        source_project_key=project.key_prefix,
        project_description=project.description,
        statuses=[
            TemplateStatus(
                ref=f"s{index + 1}",
                name=status.name,
                color=status.color,
                category=cast(StatusCategory, status.category),
                wip_limit=status.wip_limit,
                is_default=status.is_default,
                position=index,
            )
            for index, status in enumerate(statuses)
        ],
        boards=[
            TemplateBoard(ref=f"b{index + 1}", name=board.name, is_default=board.is_default)
            for index, board in enumerate(boards)
        ],
        fields=[
            TemplateField(
                name=entry.field.name,
                field_type=cast(Any, entry.field.field_type),
                description=entry.field.description,
                options=[
                    TemplateFieldOption.model_validate(option)
                    for option in (entry.field.options or [])
                ],
                is_required=entry.setting.is_required,
                default_value=entry.setting.default_value,
                position=index,
            )
            for index, entry in enumerate(fields)
        ],
        tasks=task_snapshots,
        relations=relations,
        tag_colors=tag_colors,
    )


# --- library lookup ----------------------------------------------------------


async def _project_template(db: AsyncSession, template_id: int) -> ProjectTemplate:
    row = await db.get(ProjectTemplate, template_id)
    if row is None:
        raise not_found("Project template")
    return row


async def _task_template(db: AsyncSession, template_id: int) -> TaskTemplate:
    row = await db.get(TaskTemplate, template_id)
    if row is None:
        raise not_found("Task template")
    return row


async def _workspace_template(
    db: AsyncSession,
    user: User,
    workspace_id: int,
    template_id: int,
    *,
    workspace_minimum: str,
    project_minimum: str,
) -> tuple[ProjectTemplate, Workspace, str, Project, str]:
    """Resolve a project template inside its workspace and source project.

    A template is derived project content, so it inherits the source
    project's visibility: an invisible workspace or project is the same 404
    as a missing template, and a visible one with an insufficient project
    role is 403. Returns (template, workspace, workspace role, project,
    project role).
    """
    workspace, workspace_role = await require_workspace_role(
        db, user, workspace_id, workspace_minimum
    )
    row = await _project_template(db, template_id)
    if row.workspace_id != workspace.id:
        raise not_found("Project template")
    source = await get_project(db, row.source_project_id)
    if source is None:
        raise not_found("Project template")
    pair = await get_accessible_project(db, user, source.id)
    if pair is None:
        raise not_found("Project template")
    project, project_role = pair
    if not has_role(project_role, project_minimum):
        raise forbidden()
    return row, workspace, workspace_role, project, project_role


async def _workspace_task_template(
    db: AsyncSession, user: User, workspace_id: int, template_id: int, minimum: str
) -> tuple[TaskTemplate, Workspace]:
    workspace, _role = await require_workspace_role(db, user, workspace_id, minimum)
    row = await _task_template(db, template_id)
    if row.workspace_id != workspace.id:
        raise not_found("Task template")
    return row, workspace


async def _template_workspace(
    db: AsyncSession, user: User, workspace_id: int, minimum: str
) -> Workspace:
    workspace, _role = await require_workspace_role(db, user, workspace_id, minimum)
    return workspace


async def _name_taken(
    db: AsyncSession,
    model: type[ProjectTemplate] | type[TaskTemplate],
    workspace_id: int,
    name: str,
    *,
    exclude_id: int | None = None,
) -> bool:
    stmt = select(model.id).where(model.workspace_id == workspace_id, model.name == name.strip())
    if exclude_id is not None:
        stmt = stmt.where(model.id != exclude_id)
    return await db.scalar(stmt.limit(1)) is not None


# --- project-template library ------------------------------------------------


async def list_project_templates(
    db: AsyncSession,
    user: User,
    workspace_id: int,
    *,
    include_archived: bool = False,
    limit: int | None = None,
    offset: int = 0,
) -> Items[ProjectTemplateRead]:
    """List templates from projects the caller can see (workspace viewer+).

    A template is derived project content: rows whose source project is
    invisible (no project membership, soft-deleted, or in a deleted
    workspace) are omitted entirely, so the listing never leaks names or
    counts of private projects.
    """
    workspace = await _template_workspace(db, user, workspace_id, "viewer")
    visible = await visible_project_ids(db, user, workspace.id)
    if visible is None:  # pragma: no cover - require_workspace_role proved membership
        return Items(items=[])
    stmt = select(ProjectTemplate).where(
        ProjectTemplate.workspace_id == workspace.id,
        ProjectTemplate.source_project_id.in_(visible),
    )
    if not include_archived:
        stmt = stmt.where(ProjectTemplate.is_archived.is_(False))
    rows = (
        await db.scalars(
            paginate(
                stmt.order_by(ProjectTemplate.name, ProjectTemplate.id),
                limit=limit,
                offset=offset,
            )
        )
    ).all()
    return Items(items=[_project_template_read(row) for row in rows])


async def get_project_template(
    db: AsyncSession, user: User, workspace_id: int, template_id: int
) -> ProjectTemplateDetailRead:
    """Read one project template including its snapshot (viewer+)."""
    row, _workspace, _workspace_role, _project, _project_role = await _workspace_template(
        db,
        user,
        workspace_id,
        template_id,
        workspace_minimum="viewer",
        project_minimum="viewer",
    )
    snapshot = _parse_snapshot(row.snapshot)
    return ProjectTemplateDetailRead(**_project_template_read(row).model_dump(), snapshot=snapshot)


async def create_project_template(
    db: AsyncSession, user: User, workspace_id: int, payload: ProjectTemplateCreate
) -> ProjectTemplateRead:
    """Save an existing project as a workspace template (project member+)."""
    workspace, _role = await require_workspace_role(db, user, workspace_id, "member")
    project, _project_role = await require_project_role(db, user, payload.project_id, "member")
    if project.workspace_id != workspace.id:
        raise not_found("Project")
    if await _name_taken(db, ProjectTemplate, workspace.id, payload.name):
        raise conflict("template_name_taken", "A project template with that name already exists.")
    count = await db.scalar(
        select(func.count())
        .select_from(ProjectTemplate)
        .where(ProjectTemplate.workspace_id == workspace.id)
    )
    if count is not None and int(count) >= MAX_TEMPLATES_PER_WORKSPACE:
        raise conflict(
            "template_limit",
            f"This workspace already has {MAX_TEMPLATES_PER_WORKSPACE} project templates.",
        )
    snapshot = await build_project_snapshot(db, project)
    row = ProjectTemplate(
        workspace_id=workspace.id,
        source_project_id=project.id,
        name=payload.name,
        description=payload.description,
        snapshot=snapshot.model_dump(mode="json"),
        created_by_id=user.id,
    )
    db.add(row)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise conflict(
            "template_name_taken", "A project template with that name already exists."
        ) from None
    return _project_template_read(row)


async def update_project_template(
    db: AsyncSession,
    user: User,
    workspace_id: int,
    template_id: int,
    payload: ProjectTemplatePatch,
) -> ProjectTemplateRead:
    """Rename/describe/archive a project template (workspace admin+)."""
    row, _workspace, _workspace_role, _project, _project_role = await _workspace_template(
        db,
        user,
        workspace_id,
        template_id,
        workspace_minimum="admin",
        project_minimum="viewer",
    )
    data = payload.model_dump(exclude_unset=True)
    if "name" in data and data["name"] is None:
        raise validation_error(
            "validation_error", "Request validation failed.", "name", "Input should be a string"
        )
    if "name" in data and data["name"] is not None:
        if await _name_taken(
            db, ProjectTemplate, row.workspace_id, str(data["name"]), exclude_id=row.id
        ):
            raise conflict(
                "template_name_taken", "A project template with that name already exists."
            )
        row.name = str(data["name"])
    if "description" in data:
        row.description = cast(str | None, data["description"])
    if "is_archived" in data and data["is_archived"] is not None:
        row.is_archived = bool(data["is_archived"])
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise conflict(
            "template_name_taken", "A project template with that name already exists."
        ) from None
    return _project_template_read(row)


async def delete_project_template(
    db: AsyncSession, user: User, workspace_id: int, template_id: int
) -> None:
    """Delete a project template (workspace admin+)."""
    row, _workspace, _workspace_role, _project, _project_role = await _workspace_template(
        db,
        user,
        workspace_id,
        template_id,
        workspace_minimum="admin",
        project_minimum="viewer",
    )
    await db.delete(row)
    await db.commit()


# --- task-template library ---------------------------------------------------


def _normalize_tag_names(tag_names: list[str] | None) -> list[str]:
    """Trim and de-duplicate tag names (first occurrence wins)."""
    seen: set[str] = set()
    normalized: list[str] = []
    for raw in tag_names or []:
        name = raw.strip()
        if name and name not in seen:
            seen.add(name)
            normalized.append(name)
    return normalized


def _validate_task_template_payload(
    *,
    tag_names: list[str] | None,
    subtasks: list[TaskTemplateSubtask] | None,
) -> None:
    if tag_names is not None:
        if len(tag_names) > MAX_TEMPLATE_TAGS:
            raise validation_error(
                "invalid_template", "Too many tags.", "tag_names", "Keep at most 500 tags."
            )
        for name in tag_names:
            if not name.strip() or len(name.strip()) > 50:
                raise validation_error(
                    "invalid_template",
                    "Invalid tag name.",
                    "tag_names",
                    "Tag names are 1-50 characters.",
                )
    if subtasks is not None and len(subtasks) > MAX_TEMPLATE_SUBTASKS:
        raise validation_error(
            "invalid_template",
            "Too many subtasks.",
            "subtasks",
            f"At most {MAX_TEMPLATE_SUBTASKS} subtasks are supported.",
        )


async def list_task_templates(
    db: AsyncSession,
    user: User,
    workspace_id: int,
    *,
    include_archived: bool = False,
    limit: int | None = None,
    offset: int = 0,
) -> Items[TaskTemplateRead]:
    """List the workspace task-template library (viewer+)."""
    workspace = await _template_workspace(db, user, workspace_id, "viewer")
    stmt = select(TaskTemplate).where(TaskTemplate.workspace_id == workspace.id)
    if not include_archived:
        stmt = stmt.where(TaskTemplate.is_archived.is_(False))
    rows = (
        await db.scalars(
            paginate(
                stmt.order_by(TaskTemplate.name, TaskTemplate.id),
                limit=limit,
                offset=offset,
            )
        )
    ).all()
    return Items(items=[_task_template_read(row) for row in rows])


async def get_task_template(
    db: AsyncSession, user: User, workspace_id: int, template_id: int
) -> TaskTemplateRead:
    """Read one task template (viewer+)."""
    row, _workspace = await _workspace_task_template(db, user, workspace_id, template_id, "viewer")
    return _task_template_read(row)


async def create_task_template(
    db: AsyncSession, user: User, workspace_id: int, payload: TaskTemplateCreate
) -> TaskTemplateRead:
    """Create a reusable task definition (workspace member+)."""
    workspace = await _template_workspace(db, user, workspace_id, "member")
    if await _name_taken(db, TaskTemplate, workspace.id, payload.name):
        raise conflict("template_name_taken", "A task template with that name already exists.")
    count = await db.scalar(
        select(func.count())
        .select_from(TaskTemplate)
        .where(TaskTemplate.workspace_id == workspace.id)
    )
    if count is not None and int(count) >= MAX_TEMPLATES_PER_WORKSPACE:
        raise conflict(
            "template_limit",
            f"This workspace already has {MAX_TEMPLATES_PER_WORKSPACE} task templates.",
        )
    _validate_task_template_payload(tag_names=payload.tag_names, subtasks=payload.subtasks)
    row = TaskTemplate(
        workspace_id=workspace.id,
        name=payload.name,
        description=payload.description,
        title=payload.title,
        description_json=payload.description_json,
        priority=payload.priority,
        estimate=payload.estimate,
        status_name=payload.status_name,
        custom_fields=payload.custom_fields,
        tag_names=_normalize_tag_names(payload.tag_names),
        subtasks=[subtask.model_dump(mode="json") for subtask in payload.subtasks],
        created_by_id=user.id,
    )
    db.add(row)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise conflict(
            "template_name_taken", "A task template with that name already exists."
        ) from None
    return _task_template_read(row)


async def update_task_template(
    db: AsyncSession,
    user: User,
    workspace_id: int,
    template_id: int,
    payload: TaskTemplatePatch,
) -> TaskTemplateRead:
    """Edit a task template (workspace admin+); explicit null clears."""
    row, _workspace = await _workspace_task_template(db, user, workspace_id, template_id, "admin")
    data = payload.model_dump(exclude_unset=True)
    if "name" in data and data["name"] is None:
        raise validation_error(
            "validation_error", "Request validation failed.", "name", "Input should be a string"
        )
    if "name" in data and data["name"] is not None:
        if await _name_taken(
            db, TaskTemplate, row.workspace_id, str(data["name"]), exclude_id=row.id
        ):
            raise conflict("template_name_taken", "A task template with that name already exists.")
        row.name = str(data["name"])
    for field_name in ("title", "priority"):
        if field_name in data and data[field_name] is None:
            raise validation_error(
                "validation_error",
                "Request validation failed.",
                field_name,
                "Input should be a string",
            )
    for field_name in (
        "description",
        "title",
        "description_json",
        "priority",
        "estimate",
        "status_name",
        "custom_fields",
    ):
        if field_name in data:
            setattr(row, field_name, data[field_name])
    if "tag_names" in data:
        tag_names = cast(list[str] | None, data["tag_names"])
        _validate_task_template_payload(tag_names=tag_names, subtasks=None)
        row.tag_names = _normalize_tag_names(tag_names)
    if "subtasks" in data:
        raw_subtasks = data["subtasks"]
        subtasks = (
            [TaskTemplateSubtask.model_validate(item) for item in raw_subtasks]
            if raw_subtasks is not None
            else []
        )
        _validate_task_template_payload(tag_names=None, subtasks=subtasks)
        row.subtasks = [subtask.model_dump(mode="json") for subtask in subtasks]
    if "is_archived" in data and data["is_archived"] is not None:
        row.is_archived = bool(data["is_archived"])
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise conflict(
            "template_name_taken", "A task template with that name already exists."
        ) from None
    return _task_template_read(row)


async def delete_task_template(
    db: AsyncSession, user: User, workspace_id: int, template_id: int
) -> None:
    """Delete a task template (workspace admin+)."""
    row, _workspace = await _workspace_task_template(db, user, workspace_id, template_id, "admin")
    await db.delete(row)
    await db.commit()


# --- idempotency -------------------------------------------------------------


def _validate_idempotency_key(key: str) -> None:
    if not key.strip() or len(key) > _IDEMPOTENCY_KEY_MAX_LENGTH:
        raise AppError(
            "idempotency_key_invalid",
            f"Idempotency-Key must be a non-empty string of at most "
            f"{_IDEMPOTENCY_KEY_MAX_LENGTH} characters.",
            400,
        )


def _in_progress_error() -> AppError:
    return conflict(
        "idempotency_in_progress",
        "A request with this Idempotency-Key is still in progress; retry later.",
    )


def _is_lock_timeout_error(exc: DBAPIError) -> bool:
    return getattr(getattr(exc, "orig", None), "sqlstate", None) == "55P03"


async def _claim(
    db: AsyncSession, *, scope_hash: str, key_hash: str, fingerprint: str
) -> tuple[int | None, TemplateInstantiation | None]:
    """Insert the in-progress claim; return (claimed id, conflicting row)."""
    statement = (
        pg_insert(TemplateInstantiation)
        .values(
            scope_hash=scope_hash,
            key_hash=key_hash,
            fingerprint=fingerprint,
            response_status=_IDEMPOTENCY_IN_PROGRESS_STATUS,
            response_body={},
            project_id=None,
            task_id=None,
            expires_at=utcnow() + _IDEMPOTENCY_TTL,
            created_at=utcnow(),
        )
        .on_conflict_do_nothing(constraint="uq_template_instantiation_scope_key")
        .returning(TemplateInstantiation.id)
    )
    previous_timeout = str(await db.scalar(text("SELECT current_setting('lock_timeout')")) or "0")
    try:
        async with db.begin_nested():
            await db.execute(
                text("SELECT set_config('lock_timeout', :timeout, true)"),
                {"timeout": f"{_IDEMPOTENCY_CLAIM_LOCK_TIMEOUT_MS}ms"},
            )
            claimed = await db.scalar(statement)
    except DBAPIError as exc:
        if _is_lock_timeout_error(exc):
            raise _in_progress_error() from None
        raise
    finally:
        await db.execute(
            text("SELECT set_config('lock_timeout', :timeout, true)"),
            {"timeout": previous_timeout},
        )
    if claimed is not None:
        return int(claimed), None
    row = await db.scalar(
        select(TemplateInstantiation)
        .where(
            TemplateInstantiation.scope_hash == scope_hash,
            TemplateInstantiation.key_hash == key_hash,
        )
        .execution_options(populate_existing=True)
    )
    return None, row


async def _claim_or_replay(
    db: AsyncSession,
    *,
    scope: str,
    key: str,
    fingerprint: str,
) -> tuple[int | None, TemplateInstantiation | None]:
    _validate_idempotency_key(key)
    scope_hash = _sha256_hex(scope)
    key_hash = _sha256_hex(key)
    claimed_id, row = await _claim(
        db, scope_hash=scope_hash, key_hash=key_hash, fingerprint=fingerprint
    )
    if claimed_id is not None:
        return claimed_id, None
    if row is not None and row.expires_at <= utcnow():
        await db.execute(delete(TemplateInstantiation).where(TemplateInstantiation.id == row.id))
        claimed_id, row = await _claim(
            db, scope_hash=scope_hash, key_hash=key_hash, fingerprint=fingerprint
        )
        if claimed_id is not None:
            return claimed_id, None
    if row is None:
        raise _in_progress_error()
    if row.fingerprint != fingerprint:
        raise AppError(
            "idempotency_key_reused",
            "This Idempotency-Key was already used with a different request.",
            422,
        )
    if row.response_status == _IDEMPOTENCY_IN_PROGRESS_STATUS:
        raise _in_progress_error()
    return None, row


# --- project instantiation ---------------------------------------------------


@dataclass
class _InstantiationPlan:
    warnings: list[ImportMessage] = field(default_factory=list)
    counts: TemplateInstantiateCounts = field(default_factory=TemplateInstantiateCounts)
    task_keys: dict[str, str] = field(default_factory=dict)

    def warn(self, code: str, message: str) -> None:
        if len(self.warnings) >= 200:
            return
        if any(item.code == code and item.message == message for item in self.warnings):
            return
        self.warnings.append(ImportMessage(code=code, message=message))


def _fresh_keys(count: int) -> list[str]:
    keys: list[str] = []
    previous: str | None = None
    for _ in range(count):
        current = initial_key() if previous is None else key_between(previous, None)
        keys.append(current)
        previous = current
    return keys


async def _create_project_from_snapshot(
    db: AsyncSession,
    user: User,
    workspace: Workspace,
    workspace_role: str,
    template: ProjectTemplate,
    snapshot: ProjectTemplateSnapshot,
    payload: ProjectTemplateInstantiate,
    plan: _InstantiationPlan,
) -> tuple[Project, list[Any]]:
    name = (payload.name or template.name).strip()
    if not name:
        name = "New project"
    if len(name) > 150:
        name = name[:150]
        plan.warn("project_name_truncated", "The project name was truncated to 150 characters.")
    slug = await unique_project_slug(db, workspace.id, slugify(name))
    requested_prefix = (payload.key_prefix or "").strip().upper()
    if requested_prefix and not re.fullmatch(KEY_PREFIX_PATTERN, requested_prefix):
        raise validation_error(
            "invalid_key_prefix",
            "Key prefix is invalid.",
            "key_prefix",
            "Use 2-5 uppercase letters or digits (for example DSP or WEB2).",
        )
    key_prefix = await _unique_key_prefix(db, workspace.id, requested_prefix or name)

    owner_id = payload.owner_id if payload.owner_id is not None else user.id
    owner = await db.get(User, owner_id)
    membership = (
        await db.get(WorkspaceMember, (workspace.id, owner_id)) if owner is not None else None
    )
    if owner is None or owner.is_disabled or membership is None:
        raise validation_error(
            "invalid_owner",
            "The owner must be a member of this workspace.",
            "owner_id",
            "Choose an active workspace member.",
        )
    if membership.role == GUEST_ROLE:
        # A guest is an external collaborator capped at commenter: naming one
        # as project owner would hand them a raw owner row the authz cap then
        # has to defend against on every path. Reject at the source.
        raise validation_error(
            "guest_role_limited",
            "A workspace guest cannot be a project owner.",
            "owner_id",
            "Choose a non-guest workspace member.",
        )

    project = Project(
        workspace_id=workspace.id,
        name=name,
        slug=slug,
        key_prefix=key_prefix,
        description=snapshot.project_description,
    )
    db.add(project)
    await db.flush()
    db.add(ProjectMember(project_id=project.id, user_id=owner_id, role="owner"))
    if owner_id != user.id:
        db.add(ProjectMember(project_id=project.id, user_id=user.id, role="admin"))
    db.add(ProjectTaskSequence(project_id=project.id, next_number=1))

    status_rows: list[TaskStatus] = []
    status_keys = _fresh_keys(len(snapshot.statuses) or 1)
    for index, status_spec in enumerate(snapshot.statuses):
        status_row = TaskStatus(
            project_id=project.id,
            name=status_spec.name,
            color=status_spec.color,
            position_key=status_keys[index],
            category=status_spec.category,
            wip_limit=status_spec.wip_limit,
            is_default=status_spec.is_default,
        )
        db.add(status_row)
        status_rows.append(status_row)
    if not status_rows:
        db.add(
            TaskStatus(
                project_id=project.id,
                name="Todo",
                category="todo",
                position_key=status_keys[0],
                is_default=True,
            )
        )
    await db.flush()
    if status_rows and sum(1 for row in status_rows if row.is_default) != 1:
        for row in status_rows:
            row.is_default = row is status_rows[0]
    all_status_rows = (
        await db.scalars(select(TaskStatus).where(TaskStatus.project_id == project.id))
    ).all()
    status_by_name = {row.name: row for row in all_status_rows}
    # Refs distinguish duplicate status names; the name map is the fallback
    # for snapshots written before refs existed.
    status_by_ref = {
        spec.ref: row
        for spec, row in zip(snapshot.statuses, status_rows, strict=True)
        if spec.ref is not None
    }
    # Duplicate names make the name map ambiguous, so the default comes from
    # the rows themselves, not from the collapsed map.
    default_status = next((row for row in all_status_rows if row.is_default), None)
    if default_status is None:  # pragma: no cover - repaired above
        default_status = all_status_rows[0]

    board_rows: list[Board] = []
    for board_spec in snapshot.boards:
        board_row = Board(
            project_id=project.id, name=board_spec.name, is_default=board_spec.is_default
        )
        db.add(board_row)
        board_rows.append(board_row)
    if not board_rows:
        db.add(Board(project_id=project.id, name="Board", is_default=True))
    await db.flush()
    boards = (await db.scalars(select(Board).where(Board.project_id == project.id))).all()
    if len(boards) and sum(1 for board_entity in boards if board_entity.is_default) != 1:
        for board_entity in boards:
            board_entity.is_default = board_entity is boards[0]
    board_by_name = {board_entity.name: board_entity for board_entity in boards}
    board_by_ref = {
        spec.ref: row
        for spec, row in zip(snapshot.boards, board_rows, strict=True)
        if spec.ref is not None
    }
    default_board = next(
        (board_entity for board_entity in boards if board_entity.is_default),
        boards[0] if boards else None,
    )

    fields_by_name: dict[str, CustomField] = {}
    required_settings: list[tuple[ProjectCustomField, bool]] = []
    field_keys = _fresh_keys(len(snapshot.fields))
    existing_fields = {
        field.name.lower(): field
        for field in (
            await db.scalars(select(CustomField).where(CustomField.workspace_id == workspace.id))
        ).all()
    }
    for index, field_spec in enumerate(snapshot.fields):
        field = existing_fields.get(field_spec.name.lower())
        if field is not None:
            if field.field_type != field_spec.field_type:
                plan.warn(
                    "field_type_mismatch",
                    f"Custom field {field_spec.name!r} exists with type "
                    f"{field.field_type!r}; the template's {field_spec.field_type!r} "
                    "values were skipped.",
                )
                continue
            if field.is_archived:
                plan.warn(
                    "field_archived",
                    f"Custom field {field_spec.name!r} is archived; it was not enabled.",
                )
                continue
        else:
            # The workspace field library is normally admin-managed; a
            # template can only recreate a definition that was deleted after
            # the snapshot when the instantiating user may administer it.
            if not has_role(workspace_role, "admin"):
                plan.warn(
                    "field_definition_missing",
                    f"Custom field {field_spec.name!r} no longer exists in this "
                    "workspace; ask a workspace admin to recreate it, then retry.",
                )
                continue
            field = CustomField(
                workspace_id=workspace.id,
                name=field_spec.name,
                field_type=field_spec.field_type,
                description=field_spec.description,
                options=[option.model_dump() for option in field_spec.options],
            )
            db.add(field)
            await db.flush()
            existing_fields[field.name.lower()] = field
        existing_setting = await db.get(ProjectCustomField, (project.id, field.id))
        if existing_setting is None:
            default_value = None
            if field_spec.default_value is not None:
                try:
                    parsed = parse_value(field, field_spec.default_value, "default_value")
                    default_value = parsed.value_json if parsed is not None else None
                except AppError:
                    plan.warn(
                        "field_default_dropped",
                        f"Field {field_spec.name!r}: the template default value is "
                        "invalid for the existing definition and was dropped.",
                    )
            setting = ProjectCustomField(
                project_id=project.id,
                field_id=field.id,
                # Required is enforced only after the snapshot's tasks exist:
                # a task that predates a later-required field must still
                # instantiate (missing values are a warning, not a failure).
                is_required=False,
                default_value=default_value,
                position_key=field_keys[index],
            )
            db.add(setting)
            required_settings.append((setting, field_spec.is_required))
            plan.counts.fields += 1
        fields_by_name[field_spec.name] = field
    await db.flush()

    tag_by_name = {
        tag.name: tag
        for tag in (await db.scalars(select(Tag).where(Tag.workspace_id == workspace.id))).all()
    }

    base_date = payload.start_date or date.today()
    task_rows: dict[str, Task] = {}
    # Creation order is the snapshot's board order: status order, then the
    # recorded per-status position. Parents are still created before their
    # subtasks by the two-pass loop below.
    status_order = {spec.ref: index for index, spec in enumerate(snapshot.statuses) if spec.ref}
    pending = sorted(
        snapshot.tasks,
        key=lambda task_spec: (
            status_order.get(task_spec.status_ref or "", len(status_order)),
            task_spec.position,
            task_spec.ref,
        ),
    )
    activity_rows: list[Any] = []
    guard = 0
    while pending and guard <= len(snapshot.tasks):
        guard += 1
        progressed = False
        remaining: list[TemplateTask] = []
        for task_spec in pending:
            if task_spec.parent_ref is not None and task_spec.parent_ref not in task_rows:
                remaining.append(task_spec)
                continue
            status = status_by_ref.get(task_spec.status_ref or "")
            if status is None:
                status = status_by_name.get(task_spec.status)
            if status is None:
                status = default_status
                plan.warn(
                    "status_missing",
                    f"Task {task_spec.ref}: status {task_spec.status!r} is not in the "
                    "template; the default status was used.",
                )
            board = board_by_ref.get(task_spec.board_ref or "")
            if board is None and task_spec.board:
                board = board_by_name.get(task_spec.board)
            if task_spec.board and board is None:
                plan.warn(
                    "board_missing",
                    f"Task {task_spec.ref}: board {task_spec.board!r} is not in the "
                    "template; the default board was used.",
                )
            board = board or default_board
            assignee_id = await _resolve_assignee(
                db,
                user,
                project,
                task_spec.assignee,
                payload.assignee_policy,
                owner_id,
                plan,
                task_spec.ref,
            )
            co_assignee_ids = await _resolve_co_assignees(
                db,
                project,
                task_spec.co_assignees,
                assignee_id,
                payload.assignee_policy,
                plan,
                task_spec.ref,
            )
            field_values = []
            for field_name, raw in task_spec.custom_fields.items():
                field = fields_by_name.get(field_name)
                if field is None:
                    plan.warn(
                        "custom_field_missing",
                        f"Task {task_spec.ref}: custom field {field_name!r} was not "
                        "enabled; its value was dropped.",
                    )
                    continue
                try:
                    parsed = parse_value(field, raw, f"custom_fields.{field_name}")
                except AppError:
                    plan.warn(
                        "custom_field_invalid",
                        f"Task {task_spec.ref}: custom field {field_name!r} has a "
                        "value that does not fit the target definition; it was dropped.",
                    )
                    continue
                if parsed is not None:
                    field_values.append({"field_id": field.id, "value": parsed.value_json})
            create_payload = TaskCreate(
                title=task_spec.title,
                description_json=task_spec.description_json,
                status_id=status.id,
                board_id=board.id if board is not None else None,
                parent_task_id=(
                    task_rows[task_spec.parent_ref].id if task_spec.parent_ref is not None else None
                ),
                priority=task_spec.priority,
                assignee_id=assignee_id,
                assignees=(
                    [assignee_id, *co_assignee_ids]
                    if assignee_id is not None
                    else (co_assignee_ids or None)
                ),
                start_date=(
                    shift_date(
                        base_date,
                        task_spec.start_offset,
                        skip_weekends=payload.skip_weekends,
                    )
                    if task_spec.start_offset is not None
                    else None
                ),
                due_date=(
                    shift_date(
                        base_date,
                        task_spec.due_offset,
                        skip_weekends=payload.skip_weekends,
                    )
                    if task_spec.due_offset is not None
                    else None
                ),
                estimate=task_spec.estimate,
                custom_fields=task_spec.legacy_custom_fields or None,
                custom_field_values=cast(Any, field_values),
            )
            try:
                created_task, activity_row = await _create_task_flush(
                    db, user, project, create_payload
                )
            except AppError as error:
                plan.warn(
                    "task_skipped",
                    f"Task {task_spec.ref} ({task_spec.title!r}) was skipped: {error.message}",
                )
                continue
            activity_rows.append(activity_row)
            task_rows[task_spec.ref] = created_task
            plan.task_keys[task_spec.ref] = f"{project.key_prefix}-{created_task.task_number}"
            if task_spec.parent_ref is None:
                plan.counts.tasks += 1
            else:
                plan.counts.subtasks += 1
            for tag_name in task_spec.tags:
                tag = tag_by_name.get(tag_name)
                if tag is None:
                    tag = Tag(
                        workspace_id=workspace.id,
                        name=tag_name,
                        color=snapshot.tag_colors.get(tag_name),
                    )
                    db.add(tag)
                    await db.flush()
                    tag_by_name[tag_name] = tag
                    plan.counts.tags_created += 1
                else:
                    plan.counts.tags_reused += 1
                db.add(TaskTag(task_id=created_task.id, tag_id=tag.id))
            progressed = True
        pending = remaining
        if not progressed:
            break
    for leftover in pending:
        plan.warn(
            "task_skipped",
            f"Task {leftover.ref} ({leftover.title!r}) was skipped: its parent was not created.",
        )

    seen_relations: set[tuple[int, int, str]] = set()
    for relation in snapshot.relations:
        relation_task = task_rows.get(relation.task_ref)
        relation_other = task_rows.get(relation.other_ref)
        if relation_task is None or relation_other is None or relation_task.id == relation_other.id:
            plan.warn(
                "relation_skipped",
                f"Relation {relation.task_ref}->{relation.other_ref} was skipped "
                "(missing task or self relation).",
            )
            continue
        relation_key = (relation_task.id, relation_other.id, relation.relation)
        if relation_key in seen_relations:
            continue
        seen_relations.add(relation_key)
        db.add(
            TaskRelation(
                task_id=relation_task.id,
                related_task_id=relation_other.id,
                relation=relation.relation,
            )
        )
        plan.counts.relations += 1
    for setting, is_required in required_settings:
        setting.is_required = is_required
    await db.flush()
    return project, activity_rows


async def _resolve_assignee(
    db: AsyncSession,
    user: User,
    project: Project,
    assignee: TemplateAssignee | None,
    policy: AssigneePolicy,
    owner_id: int,
    plan: _InstantiationPlan,
    ref: str,
) -> int | None:
    if assignee is None or policy == "drop":
        return None
    if policy == "owner":
        candidate = owner_id
    elif policy == "caller":
        candidate = user.id
    elif assignee.role == "owner":
        candidate = owner_id
    else:
        candidate = assignee.user_id
    target = await db.get(User, candidate)
    if (
        target is None
        or target.is_disabled
        or await effective_project_role(db, target, project) is None
    ):
        if policy == "preserve":
            plan.warn(
                "assignee_dropped",
                f"Task {ref}: assignee user {candidate} has no access to the new project; "
                "the assignment was dropped.",
            )
        return None
    plan.counts.assignees += 1
    return candidate


async def _resolve_co_assignees(
    db: AsyncSession,
    project: Project,
    co_assignees: list[TemplateAssignee],
    primary_id: int | None,
    policy: AssigneePolicy,
    plan: _InstantiationPlan,
    ref: str,
) -> list[int]:
    """Keep snapshot collaborators that still have access to the new project.

    The primary's ``assignee_policy`` does not remap collaborators: "drop"
    drops the whole set, every other policy preserves a collaborator when they
    are an enabled user with project access and warns otherwise.
    """
    if policy == "drop":
        return []
    resolved: list[int] = []
    for entry in co_assignees:
        candidate = entry.user_id
        target = await db.get(User, candidate)
        if (
            target is None
            or target.is_disabled
            or await effective_project_role(db, target, project) is None
        ):
            plan.warn(
                "assignee_dropped",
                f"Task {ref}: assignee user {candidate} has no access to the new "
                "project; the assignment was dropped.",
            )
            continue
        if candidate != primary_id and candidate not in resolved:
            resolved.append(candidate)
            plan.counts.assignees += 1
    return resolved


async def instantiate_project_template(
    db: AsyncSession,
    user: User,
    workspace_id: int,
    template_id: int,
    payload: ProjectTemplateInstantiate,
    idempotency_key: str | None = None,
) -> ProjectTemplateInstantiateRead:
    """Create a project from a template (workspace and project member+).

    Dates shift from ``start_date`` (today when omitted) by the snapshot's
    day offsets; ``skip_weekends`` counts Mon-Fri days only. Assignees follow
    ``assignee_policy``: drop (default), owner, caller, or preserve (a source
    user kept only when they can access the new project).
    """
    template, workspace, workspace_role, _source_project, project_role = await _workspace_template(
        db,
        user,
        workspace_id,
        template_id,
        # Project visibility is checked first so a non-member always sees
        # the same 404 as a missing template; the role gates come after.
        workspace_minimum="viewer",
        project_minimum="viewer",
    )
    if not has_role(workspace_role, "member") or not has_role(project_role, "member"):
        raise forbidden()
    if template.is_archived:
        raise conflict("template_archived", "This template is archived; unarchive it first.")
    snapshot = _parse_snapshot(template.snapshot)

    claimed_id: int | None = None
    if idempotency_key is not None:
        scope = _canonical([workspace.id, user.id, _PROJECT_INSTANTIATE_ENDPOINT])
        fingerprint = _sha256_hex(_canonical([template.id, payload.model_dump(mode="json")]))
        claimed_id, replay = await _claim_or_replay(
            db, scope=scope, key=idempotency_key, fingerprint=fingerprint
        )
        if replay is not None:
            return ProjectTemplateInstantiateRead.model_validate(replay.response_body).model_copy(
                update={"replayed": True}
            )

    plan = _InstantiationPlan()
    project, activity_rows = await _create_project_from_snapshot(
        db, user, workspace, workspace_role, template, snapshot, payload, plan
    )
    activity_row = None
    from app.activity import record_activity

    activity_row = await record_activity(
        db,
        workspace_id=workspace.id,
        project_id=project.id,
        task_id=None,
        actor_id=user.id,
        verb="project.created_from_template",
        changes={
            "template_id": template.id,
            "template_name": template.name,
            "counts": plan.counts.model_dump(),
        },
    )
    caller_is_owner = payload.owner_id is None or payload.owner_id == user.id
    result = ProjectTemplateInstantiateRead(
        project=project_read(project, "owner" if caller_is_owner else "admin"),
        counts=plan.counts,
        warnings=plan.warnings,
        task_keys=plan.task_keys,
    )
    if claimed_id is not None:
        await db.execute(
            update(TemplateInstantiation)
            .where(TemplateInstantiation.id == claimed_id)
            .values(
                response_status=201,
                response_body=result.model_dump(mode="json"),
                project_id=project.id,
            )
        )
    await db.commit()
    for row in [*activity_rows, activity_row]:
        await publish_activity_row(db, row)
    return result


# --- task-template instantiation --------------------------------------------


async def _resolve_task_template_fields(
    db: AsyncSession,
    project: Project,
    template: TaskTemplate,
    plan: _InstantiationPlan,
) -> list[dict[str, Any]]:
    fields = await enabled_fields(db, project.id)
    by_name = {entry.field.name: entry.field for entry in fields}
    values: list[dict[str, Any]] = []
    for name, raw in (template.custom_fields or {}).items():
        field = by_name.get(name)
        if field is None:
            plan.warn(
                "custom_field_missing",
                f"Custom field {name!r} is not enabled in this project; its value was dropped.",
            )
            continue
        try:
            parsed = parse_value(field, raw, f"custom_fields.{name}")
        except AppError:
            plan.warn(
                "custom_field_invalid",
                f"Custom field {name!r}: the stored value is invalid here and was dropped.",
            )
            continue
        if parsed is not None:
            values.append({"field_id": field.id, "value": parsed.value_json})
    return values


async def _attach_template_tags(
    db: AsyncSession,
    workspace_id: int,
    task: Task,
    tag_names: list[str],
    plan: _InstantiationPlan,
) -> None:
    if not tag_names:
        return
    tags = {
        tag.name: tag
        for tag in (await db.scalars(select(Tag).where(Tag.workspace_id == workspace_id))).all()
    }
    seen: set[str] = set()
    for name in tag_names:
        if name in seen:
            continue
        seen.add(name)
        tag = tags.get(name)
        if tag is None:
            tag = Tag(workspace_id=workspace_id, name=name)
            db.add(tag)
            await db.flush()
            tags[name] = tag
            plan.counts.tags_created += 1
        else:
            plan.counts.tags_reused += 1
        db.add(TaskTag(task_id=task.id, tag_id=tag.id))


async def instantiate_task_template(
    db: AsyncSession,
    user: User,
    project_id: int,
    template_id: int,
    payload: TaskTemplateInstantiate,
    idempotency_key: str | None = None,
) -> TaskTemplateInstantiateRead:
    """Create a task (and its subtasks) from a task template (project member+)."""
    project, _role = await require_project_role(db, user, project_id, "member")
    template = await _task_template(db, template_id)
    if template.workspace_id != project.workspace_id:
        raise not_found("Task template")
    if template.is_archived:
        raise conflict("template_archived", "This template is archived; unarchive it first.")

    claimed_id: int | None = None
    if idempotency_key is not None:
        scope = _canonical([project.id, user.id, _TASK_INSTANTIATE_ENDPOINT])
        fingerprint = _sha256_hex(_canonical([template.id, payload.model_dump(mode="json")]))
        claimed_id, replay = await _claim_or_replay(
            db, scope=scope, key=idempotency_key, fingerprint=fingerprint
        )
        if replay is not None:
            return TaskTemplateInstantiateRead.model_validate(replay.response_body).model_copy(
                update={"replayed": True}
            )

    plan = _InstantiationPlan()
    status_id = payload.status_id
    if status_id is None and template.status_name:
        status_id = await db.scalar(
            select(TaskStatus.id).where(
                TaskStatus.project_id == project.id,
                TaskStatus.name == template.status_name,
            )
        )
        if status_id is None:
            plan.warn(
                "status_missing",
                f"Status {template.status_name!r} does not exist here; "
                "the default status was used.",
            )
    values = await _resolve_task_template_fields(db, project, template, plan)
    create_payload = TaskCreate(
        title=payload.title or template.title,
        description_json=template.description_json,
        status_id=status_id,
        board_id=payload.board_id,
        priority=cast(Any, template.priority),
        assignee_id=payload.assignee_id,
        parent_task_id=payload.parent_task_id,
        start_date=payload.start_date,
        due_date=payload.due_date,
        is_milestone=payload.is_milestone,
        estimate=template.estimate,
        custom_field_values=cast(Any, values),
    )
    task, activity_row = await _create_task_flush(db, user, project, create_payload)
    activity_rows = [activity_row]
    await _attach_template_tags(
        db, project.workspace_id, task, [str(name) for name in template.tag_names or []], plan
    )
    subtask_ids: list[int] = []
    for item in template.subtasks or []:
        try:
            subtask = TaskTemplateSubtask.model_validate(item)
        except ValidationError:  # pragma: no cover - written by us
            continue
        child, child_row = await _create_task_flush(
            db,
            user,
            project,
            TaskCreate(
                title=subtask.title,
                description_json=subtask.description_json,
                priority=subtask.priority,
                estimate=subtask.estimate,
                parent_task_id=task.id,
            ),
        )
        subtask_ids.append(child.id)
        activity_rows.append(child_row)
    read = await _build_read(db, user, project, task)
    result = TaskTemplateInstantiateRead(task=read, subtask_ids=subtask_ids, warnings=plan.warnings)
    if claimed_id is not None:
        await db.execute(
            update(TemplateInstantiation)
            .where(TemplateInstantiation.id == claimed_id)
            .values(
                response_status=201,
                response_body=result.model_dump(mode="json"),
                task_id=task.id,
            )
        )
    await db.commit()
    for row in activity_rows:
        await publish_activity_row(db, row)
    return result
