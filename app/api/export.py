"""Project export: full JSON snapshot or flat CSV task rows (Task 12).

Member+ only, after the usual visibility resolution (invisible projects
are 404). The JSON export carries the project, statuses, boards, every
non-deleted task (subtasks included, orphans of deleted parents excluded
by the shared reachability rule) with tags/watchers/relations and
attachment *metadata* -- attachment bytes never leave the server and no
``storage_key`` is ever emitted -- plus live comments with ``body_json``.
Deleted rows are excluded everywhere. The CSV export is flat task rows
with a UTF-8 BOM so spreadsheet tools open it correctly.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Sequence
from datetime import date, datetime
from typing import cast

from fastapi import APIRouter, Query, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import Caller, DbSession
from app.api.errors import validation_error
from app.api.schemas.boards import board_read
from app.api.schemas.export import (
    ExportAttachmentRead,
    ExportCommentRead,
    ExportTaskRead,
    ProjectExportRead,
)
from app.api.schemas.projects import ProjectRead, project_read
from app.api.schemas.statuses import status_read, status_summary
from app.api.schemas.tasks import RelationRead, TaskPriority, tag_read
from app.models import (
    Attachment,
    Board,
    Comment,
    Project,
    Tag,
    Task,
    TaskRelation,
    TaskStatus,
    TaskTag,
    TaskWatcher,
)
from app.services.authz import require_project_role
from app.services.tasks import not_orphan_condition, resolved_relation

router = APIRouter(tags=["export"])

_CSV_FIELDS = (
    "key",
    "title",
    "status",
    "priority",
    "assignee",
    "due",
    "created",
    "updated",
    "parent_key",
)


async def _export_tasks(
    db: AsyncSession, project: Project
) -> tuple[list[ExportTaskRead], list[Task], dict[int, TaskStatus]]:
    statuses = list(
        (
            await db.scalars(
                select(TaskStatus)
                .where(TaskStatus.project_id == project.id)
                .order_by(TaskStatus.position_key, TaskStatus.id)
            )
        ).all()
    )
    status_by_id = {status.id: status for status in statuses}
    tasks = list(
        (
            await db.scalars(
                select(Task)
                .where(
                    Task.project_id == project.id,
                    Task.deleted_at.is_(None),
                    not_orphan_condition(),
                )
                .order_by(TaskStatus.position_key, Task.position_key, Task.id)
                .join(TaskStatus, TaskStatus.id == Task.status_id)
            )
        ).all()
    )
    task_ids = [task.id for task in tasks]
    task_by_id = {task.id: task for task in tasks}

    tags_by_task: dict[int, list[Tag]] = {task_id: [] for task_id in task_ids}
    if task_ids:
        tag_rows = (
            await db.execute(
                select(TaskTag.task_id, Tag)
                .join(Tag, Tag.id == TaskTag.tag_id)
                .where(TaskTag.task_id.in_(task_ids))
                .order_by(TaskTag.task_id, Tag.name, Tag.id)
            )
        ).all()
        for task_id, tag in tag_rows:
            tags_by_task[int(task_id)].append(tag)

    watchers_by_task: dict[int, list[int]] = {task_id: [] for task_id in task_ids}
    if task_ids:
        watcher_rows = (
            await db.execute(
                select(TaskWatcher.task_id, TaskWatcher.user_id)
                .where(TaskWatcher.task_id.in_(task_ids))
                .order_by(TaskWatcher.task_id, TaskWatcher.user_id)
            )
        ).all()
        for task_id, user_id in watcher_rows:
            watchers_by_task[int(task_id)].append(int(user_id))

    attachments_by_task: dict[int, list[Attachment]] = {task_id: [] for task_id in task_ids}
    if task_ids:
        attachment_rows = list(
            (
                await db.scalars(
                    select(Attachment)
                    .where(
                        Attachment.task_id.in_(task_ids),
                        Attachment.deleted_at.is_(None),
                    )
                    .order_by(Attachment.created_at, Attachment.id)
                )
            ).all()
        )
        for attachment in attachment_rows:
            attachments_by_task[attachment.task_id].append(attachment)

    relations_by_task: dict[int, list[RelationRead]] = {task_id: [] for task_id in task_ids}
    if task_ids:
        relation_rows = list(
            (
                await db.scalars(
                    select(TaskRelation)
                    .where(
                        TaskRelation.task_id.in_(task_ids)
                        | TaskRelation.related_task_id.in_(task_ids)
                    )
                    .order_by(TaskRelation.id)
                )
            ).all()
        )
        for row in relation_rows:
            for owner_id, other_id in (
                (row.task_id, row.related_task_id),
                (row.related_task_id, row.task_id),
            ):
                other = task_by_id.get(other_id)
                if other is not None:
                    relations_by_task[owner_id].append(
                        resolved_relation(row, owner_id, other, project)
                    )

    def _key(task: Task) -> str:
        return f"{project.key_prefix}-{task.task_number}"

    reads: list[ExportTaskRead] = []
    for task in tasks:
        attachments = [
            ExportAttachmentRead(
                id=item.id,
                task_id=item.task_id,
                comment_id=item.comment_id,
                uploaded_by=item.uploaded_by,
                filename=item.filename,
                content_type=item.content_type,
                size_bytes=item.size_bytes,
                sha256=item.sha256,
                download_available=False,
                created_at=item.created_at,
                updated_at=item.updated_at,
            )
            for item in attachments_by_task.get(task.id, [])
        ]
        reads.append(
            ExportTaskRead(
                id=task.id,
                key=_key(task),
                task_number=task.task_number,
                project_id=task.project_id,
                workspace_id=task.workspace_id,
                board_id=task.board_id,
                parent_task_id=task.parent_task_id,
                title=task.title,
                description_json=task.description_json,
                description_text=task.description_text or "",
                priority=cast(TaskPriority, task.priority),
                status=status_summary(status_by_id[task.status_id]),
                status_id=task.status_id,
                assignee_id=task.assignee_id,
                creator_id=task.creator_id,
                due_date=task.due_date,
                start_date=task.start_date,
                estimate=task.estimate,
                completed_at=task.completed_at,
                position_key=task.position_key,
                version=task.version,
                custom_fields=task.custom_fields,
                attachment_count=len(attachments),
                tags=[tag_read(tag) for tag in tags_by_task.get(task.id, [])],
                watcher_ids=watchers_by_task.get(task.id, []),
                relations=relations_by_task.get(task.id, []),
                attachments=attachments,
                created_at=task.created_at,
                updated_at=task.updated_at,
            )
        )
    return reads, tasks, status_by_id


async def _build_export(db: AsyncSession, project: Project, role: str) -> ProjectExportRead:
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
    task_reads, _tasks, _status_by_id = await _export_tasks(db, project)
    task_ids = [task.id for task in _tasks]
    comments: list[ExportCommentRead] = []
    if task_ids:
        comment_rows = list(
            (
                await db.scalars(
                    select(Comment)
                    .where(Comment.task_id.in_(task_ids), Comment.deleted_at.is_(None))
                    .order_by(Comment.created_at, Comment.id)
                )
            ).all()
        )
        comments = [
            ExportCommentRead(
                id=comment.id,
                task_id=comment.task_id,
                author_id=comment.author_id,
                body_json=comment.body_json,
                body_text=comment.body_text or "",
                edited_at=comment.edited_at,
                created_at=comment.created_at,
                updated_at=comment.updated_at,
            )
            for comment in comment_rows
        ]
    return ProjectExportRead(
        project=cast(ProjectRead, project_read(project, role)),
        statuses=[status_read(status) for status in statuses],
        boards=[board_read(board) for board in boards],
        tasks=task_reads,
        comments=comments,
    )


# Leading characters spreadsheet apps treat as formula entry (OWASP CSV
# injection guidance). A cell whose first non-whitespace character is one
# of these gets a single-quote prefix, which spreadsheets display as a
# literal-text marker instead of evaluating the cell.
_FORMULA_PREFIXES = frozenset("=+-@|%")


def _csv_cell(value: str) -> str:
    """neutralise spreadsheet formula injection in one CSV cell."""
    stripped = value.lstrip(" \t\r\n")
    if stripped and stripped[0] in _FORMULA_PREFIXES:
        return "'" + value
    return value


def _render_csv(
    rows: Sequence[ExportTaskRead], project: Project, assignee_names: dict[int, str]
) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=_CSV_FIELDS)
    writer.writeheader()
    by_id = {row.id: row for row in rows}
    for row in rows:
        parent = by_id.get(row.parent_task_id) if row.parent_task_id is not None else None
        writer.writerow(
            {
                field: _csv_cell(value)
                for field, value in {
                    "key": row.key,
                    "title": row.title,
                    "status": row.status.name,
                    "priority": row.priority,
                    "assignee": assignee_names.get(row.assignee_id, "") if row.assignee_id else "",
                    "due": row.due_date.isoformat() if isinstance(row.due_date, date) else "",
                    "created": _iso(row.created_at),
                    "updated": _iso(row.updated_at),
                    "parent_key": parent.key if parent is not None else "",
                }.items()
            }
        )
    return "\ufeff" + buffer.getvalue()


def _iso(value: datetime) -> str:
    return value.isoformat()


@router.get("/projects/{project_id}/export")
async def export_project(
    project_id: int,
    db: DbSession,
    current: Caller,
    format: str = Query(default="json"),
) -> Response:
    """Export one visible project (member+) as JSON or flat CSV."""
    if format not in ("json", "csv"):
        raise validation_error(
            "validation_error",
            "Request validation failed.",
            "format",
            "Use format=json or format=csv.",
        )
    project, role = await require_project_role(db, current.user, project_id, "member")
    export = await _build_export(db, project, role)
    if format == "csv":
        from app.models import User

        assignee_ids = {row.assignee_id for row in export.tasks if row.assignee_id is not None}
        names: dict[int, str] = {}
        if assignee_ids:
            users = (await db.scalars(select(User).where(User.id.in_(assignee_ids)))).all()
            names = {user.id: user.display_name or user.username for user in users}
        body = _render_csv(export.tasks, project, names)
        return Response(
            content=body,
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="dispatch-{project.slug}-export.csv"'
            },
        )
    return Response(
        content=export.model_dump_json(),
        media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="dispatch-{project.slug}-export.json"'
        },
    )
