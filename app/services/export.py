"""Project export service: queries, authorization, assembly and rendering.

The export router is only an HTTP adapter: it validates the requested
format and serializes the result. Everything that reads the database,
checks project membership, assembles the export payload or renders CSV
lives here, so the transport layer stays free of domain logic.
"""

from __future__ import annotations

import csv
import io
import json
from collections.abc import AsyncIterator, Mapping, Sequence
from datetime import date, datetime
from typing import cast

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import __version__
from app.models import (
    ActivityEvent,
    Attachment,
    Board,
    Comment,
    CommentMention,
    CommentReaction,
    Project,
    ProjectTemplate,
    Tag,
    Task,
    TaskApproval,
    TaskApprovalApprover,
    TaskAssignee,
    TaskRelation,
    TaskStatus,
    TaskTag,
    TaskTemplate,
    TaskWatcher,
    TimeEntry,
    User,
    Workspace,
    WorkspaceMember,
    utcnow,
)
from app.schemas.boards import board_read
from app.schemas.export import (
    FORMAT_VERSION,
    ExportAttachmentRead,
    ExportCommentReactionRead,
    ExportCommentRead,
    ExportTaskApprovalApproverRead,
    ExportTaskApprovalRead,
    ExportTaskAssigneeRead,
    ExportTaskRead,
    ExportTimeEntryRead,
    ExportUserRead,
    ProjectExportRead,
)
from app.schemas.projects import ProjectRead, project_read
from app.schemas.statuses import status_read, status_summary
from app.schemas.tasks import RelationRead, TaskPriority, tag_read
from app.services.authz import has_role, require_project_role
from app.services.tasks import not_orphan_condition, resolved_relation
from app.vocabularies import ApprovalDecision, ApprovalPolicy, ApprovalRowState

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
    # Stable assignee identifier appended (not inserted) so existing CSV
    # consumers keep their column positions; the importer prefers it over the
    # display name in ``assignee``.
    "assignee_username",
    # Approval columns are appended for the same compatibility reason; the
    # CSV is lossy by design (state + approver usernames only).
    "approval_state",
    "approval_approvers",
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

    assignees_by_task: dict[int, list[ExportTaskAssigneeRead]] = {
        task_id: [] for task_id in task_ids
    }
    if task_ids:
        assignee_rows = (
            await db.execute(
                select(TaskAssignee.task_id, TaskAssignee.user_id, TaskAssignee.is_primary)
                .where(TaskAssignee.task_id.in_(task_ids))
                .order_by(
                    TaskAssignee.task_id, TaskAssignee.is_primary.desc(), TaskAssignee.user_id
                )
            )
        ).all()
        for task_id, user_id, is_primary in assignee_rows:
            assignees_by_task[int(task_id)].append(
                ExportTaskAssigneeRead(user_id=int(user_id), is_primary=bool(is_primary))
            )

    approvals_by_task: dict[int, ExportTaskApprovalRead] = {}
    if task_ids:
        approval_rows = (
            await db.execute(
                select(TaskApproval, TaskApprovalApprover)
                .outerjoin(
                    TaskApprovalApprover,
                    TaskApprovalApprover.approval_id == TaskApproval.id,
                )
                .where(TaskApproval.task_id.in_(task_ids))
                .order_by(TaskApproval.task_id, TaskApprovalApprover.user_id)
            )
        ).all()
        approvers_by_task: dict[int, list[ExportTaskApprovalApproverRead]] = {}
        for approval, approver in approval_rows:
            approvers = approvers_by_task.setdefault(approval.task_id, [])
            if approver is not None:
                approvers.append(
                    ExportTaskApprovalApproverRead(
                        user_id=approver.user_id,
                        decision=cast(ApprovalDecision, str(approver.decision)),
                        decided_at=approver.decided_at,
                        decision_note=approver.decision_note,
                    )
                )
            approvals_by_task[approval.task_id] = ExportTaskApprovalRead(
                state=cast(ApprovalRowState, str(approval.state)),
                policy=cast(ApprovalPolicy, str(approval.policy)),
                round=approval.round,
                requested_by_id=approval.requested_by_id,
                requested_at=approval.requested_at,
                decided_by_id=approval.decided_by_id,
                decided_at=approval.decided_at,
                decision_note=approval.decision_note,
                approvers=approvers,
            )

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
                assignees=assignees_by_task.get(task.id, []),
                creator_id=task.creator_id,
                due_date=task.due_date,
                start_date=task.start_date,
                estimate=task.estimate,
                completed_at=task.completed_at,
                position_key=task.position_key,
                version=task.version,
                custom_fields=task.custom_fields,
                is_milestone=task.is_milestone,
                approval=approvals_by_task.get(task.id),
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


async def _export_time_entries(
    db: AsyncSession,
    project: Project,
    task_ids: list[int],
    *,
    user: User | None,
    all_entries: bool,
) -> list[ExportTimeEntryRead]:
    """Completed time entries in the project visible to the exporter.

    Privacy: a plain member's archive carries only their own entries; an
    effective project admin+ (and workspace/instance export) carries every
    entry. Running timers are ephemeral and are intentionally not archived.
    """
    if not task_ids:
        return []
    stmt = select(TimeEntry).where(
        TimeEntry.project_id == project.id,
        TimeEntry.task_id.in_(task_ids),
        TimeEntry.duration_seconds.is_not(None),
    )
    if not all_entries:
        if user is None:
            return []
        stmt = stmt.where(TimeEntry.user_id == user.id)
    rows = (await db.scalars(stmt.order_by(TimeEntry.work_date, TimeEntry.id))).all()
    return [
        ExportTimeEntryRead(
            id=row.id,
            task_id=row.task_id,
            user_id=row.user_id,
            work_date=row.work_date,
            description=row.description,
            billable=bool(row.billable),
            started_at=row.started_at,
            ended_at=row.ended_at,
            duration_seconds=int(row.duration_seconds or 0),
            version=max(1, row.version),
            created_at=row.created_at,
            updated_at=row.updated_at,
        )
        for row in rows
    ]


async def _build_export(
    db: AsyncSession,
    project: Project,
    role: str,
    *,
    user: User | None = None,
    all_time_entries: bool = False,
) -> ProjectExportRead:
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
    time_entries = await _export_time_entries(
        db,
        project,
        task_ids,
        user=user,
        all_entries=all_time_entries,
    )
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
        comment_ids = [comment.id for comment in comment_rows]
        reactions_by_comment: dict[int, list[ExportCommentReactionRead]] = {}
        mentions_by_comment: dict[int, list[int]] = {}
        for reaction in (
            await db.scalars(
                select(CommentReaction)
                .where(CommentReaction.comment_id.in_(comment_ids))
                .order_by(CommentReaction.created_at, CommentReaction.id)
            )
        ).all():
            reactions_by_comment.setdefault(reaction.comment_id, []).append(
                ExportCommentReactionRead(user_id=reaction.user_id, emoji=reaction.emoji)
            )
        for mention in (
            await db.scalars(
                select(CommentMention)
                .where(CommentMention.comment_id.in_(comment_ids))
                .order_by(CommentMention.id)
            )
        ).all():
            mentions_by_comment.setdefault(mention.comment_id, []).append(mention.user_id)
        comments = [
            ExportCommentRead(
                id=comment.id,
                # The query above selected task comments only, so the shared
                # comment table's nullable task target is always set here.
                task_id=cast(int, comment.task_id),
                author_id=comment.author_id,
                body_json=comment.body_json,
                body_text=comment.body_text or "",
                edited_at=comment.edited_at,
                parent_comment_id=comment.parent_comment_id,
                resolved_at=comment.resolved_at,
                resolved_by_id=comment.resolved_by_id,
                reactions=reactions_by_comment.get(comment.id, []),
                mentioned_user_ids=mentions_by_comment.get(comment.id, []),
                created_at=comment.created_at,
                updated_at=comment.updated_at,
            )
            for comment in comment_rows
        ]
    # Only users the snapshot actually references: assignees, creators,
    # watchers, approval participants, comment authors and attachment
    # uploaders. Identity fields
    # only -- User rows also carry password_hash/oidc_subject, which the
    # ExportUserRead projection never copies.
    referenced_user_ids: set[int] = set()
    for task in task_reads:
        if task.assignee_id is not None:
            referenced_user_ids.add(task.assignee_id)
        referenced_user_ids.update(item.user_id for item in task.assignees)
        referenced_user_ids.add(task.creator_id)
        referenced_user_ids.update(task.watcher_ids)
        referenced_user_ids.update(attachment.uploaded_by for attachment in task.attachments)
        if task.approval is not None:
            referenced_user_ids.update(entry.user_id for entry in task.approval.approvers)
            if task.approval.requested_by_id is not None:
                referenced_user_ids.add(task.approval.requested_by_id)
            if task.approval.decided_by_id is not None:
                referenced_user_ids.add(task.approval.decided_by_id)
    referenced_user_ids.update(entry.user_id for entry in time_entries)
    for comment in comments:
        referenced_user_ids.add(comment.author_id)
        if comment.resolved_by_id is not None:
            referenced_user_ids.add(comment.resolved_by_id)
        referenced_user_ids.update(reaction.user_id for reaction in comment.reactions)
        referenced_user_ids.update(comment.mentioned_user_ids)
    users: list[ExportUserRead] = []
    if referenced_user_ids:
        user_rows = (
            await db.scalars(select(User).where(User.id.in_(referenced_user_ids)).order_by(User.id))
        ).all()
        users = [
            ExportUserRead(
                id=user.id,
                username=user.username,
                email=user.email,
                display_name=user.display_name,
            )
            for user in user_rows
        ]

    return ProjectExportRead(
        project=cast(ProjectRead, project_read(project, role)),
        statuses=[status_read(status) for status in statuses],
        boards=[board_read(board) for board in boards],
        tasks=task_reads,
        comments=comments,
        time_entries=time_entries,
        format_version=FORMAT_VERSION,
        exported_at=utcnow(),
        app_version=__version__,
        source_project_key=project.key_prefix,
        users=users,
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


def render_csv(rows: Sequence[ExportTaskRead], assignees: Mapping[int, tuple[str, str]]) -> str:
    """Render flat task rows.

    ``assignees`` maps a user id to ``(display name, username)``; the display
    name stays in ``assignee`` (the historical column) while the username goes
    into the appended ``assignee_username`` so a re-import can identify the
    user even when the two differ.
    """
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=_CSV_FIELDS)
    writer.writeheader()
    by_id = {row.id: row for row in rows}
    for row in rows:
        parent = by_id.get(row.parent_task_id) if row.parent_task_id is not None else None
        display, username = (
            assignees.get(row.assignee_id, ("", "")) if row.assignee_id else ("", "")
        )
        writer.writerow(
            {
                field: _csv_cell(value)
                for field, value in {
                    "key": row.key,
                    "title": row.title,
                    "status": row.status.name,
                    "priority": row.priority,
                    "assignee": display,
                    "due": row.due_date.isoformat() if isinstance(row.due_date, date) else "",
                    "created": _iso(row.created_at),
                    "updated": _iso(row.updated_at),
                    "parent_key": parent.key if parent is not None else "",
                    "assignee_username": username,
                    "approval_state": row.approval.state if row.approval is not None else "",
                    "approval_approvers": (
                        ";".join(
                            sorted(
                                assignees[entry.user_id][1]
                                for entry in row.approval.approvers
                                if entry.user_id in assignees
                            )
                        )
                        if row.approval is not None
                        else ""
                    ),
                }.items()
            }
        )
    return "\ufeff" + buffer.getvalue()


def _iso(value: datetime) -> str:
    return value.isoformat()


async def assignee_identities(
    db: AsyncSession, rows: Sequence[ExportTaskRead]
) -> dict[int, tuple[str, str]]:
    """``(display name, username)`` for every user referenced by *rows*.

    Assignees and approval approvers share the map: both are user references
    a re-import may need to resolve by username.
    """
    assignee_ids = {row.assignee_id for row in rows if row.assignee_id is not None}
    for row in rows:
        if row.approval is not None:
            assignee_ids.update(entry.user_id for entry in row.approval.approvers)
    identities: dict[int, tuple[str, str]] = {}
    if assignee_ids:
        users = (await db.scalars(select(User).where(User.id.in_(assignee_ids)))).all()
        identities = {
            user.id: (user.display_name or user.username, user.username) for user in users
        }
    return identities


async def project_export(
    db: AsyncSession, user: User, project_id: int
) -> tuple[Project, str, ProjectExportRead]:
    project, role = await require_project_role(db, user, project_id, "member")
    return (
        project,
        role,
        await _build_export(
            db,
            project,
            role,
            user=user,
            all_time_entries=has_role(role, "admin"),
        ),
    )


# ---------------------------------------------------------------------------
# Workspace / instance export: a streaming NDJSON document
# ---------------------------------------------------------------------------

#: Version of the NDJSON record stream (independent of the project archive's
#: FORMAT_VERSION: each project record embeds a complete project archive).
WORKSPACE_EXPORT_FORMAT_VERSION = "1.1.0"

_ACTIVITY_BATCH = 500


def _json_default(value: object) -> str:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    raise TypeError(f"{type(value).__name__} is not JSON serializable")


def _line(record: dict[str, object]) -> str:
    """One compact NDJSON line (datetime/date values become ISO strings)."""
    return (
        json.dumps(
            record,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
            default=_json_default,
        )
        + "\n"
    )


def _workspace_meta(workspace: Workspace) -> dict[str, object]:
    return {
        "id": workspace.id,
        "name": workspace.name,
        "slug": workspace.slug,
        "description": workspace.description,
        "created_at": workspace.created_at,
        "updated_at": workspace.updated_at,
    }


async def _workspace_record(db: AsyncSession, workspace: Workspace) -> dict[str, object]:
    members = (
        await db.execute(
            select(WorkspaceMember, User)
            .join(User, User.id == WorkspaceMember.user_id)
            .where(WorkspaceMember.workspace_id == workspace.id)
            .order_by(User.id)
        )
    ).all()
    tags = (
        await db.scalars(
            select(Tag).where(Tag.workspace_id == workspace.id).order_by(Tag.name, Tag.id)
        )
    ).all()
    return {
        "type": "workspace",
        "workspace": _workspace_meta(workspace),
        "members": [
            {
                "user_id": user.id,
                "username": user.username,
                "email": user.email,
                "display_name": user.display_name,
                "is_disabled": user.is_disabled,
                "role": member.role,
            }
            for member, user in members
        ],
        "tags": [{"id": tag.id, "name": tag.name, "color": tag.color} for tag in tags],
    }


def _template_records(
    project_templates: list[ProjectTemplate], task_templates: list[TaskTemplate]
) -> dict[str, object]:
    """The additive 'templates' NDJSON record (library metadata + snapshots)."""
    return {
        "type": "templates",
        "project_templates": [
            {
                "id": row.id,
                "workspace_id": row.workspace_id,
                "source_project_id": row.source_project_id,
                "name": row.name,
                "description": row.description,
                "is_archived": row.is_archived,
                "created_by_id": row.created_by_id,
                "created_at": row.created_at,
                "updated_at": row.updated_at,
                "snapshot": row.snapshot,
            }
            for row in project_templates
        ],
        "task_templates": [
            {
                "id": row.id,
                "workspace_id": row.workspace_id,
                "name": row.name,
                "description": row.description,
                "title": row.title,
                "description_json": row.description_json,
                "priority": row.priority,
                "estimate": row.estimate,
                "status_name": row.status_name,
                "custom_fields": row.custom_fields,
                "tag_names": row.tag_names,
                "subtasks": row.subtasks,
                "is_archived": row.is_archived,
                "created_by_id": row.created_by_id,
                "created_at": row.created_at,
                "updated_at": row.updated_at,
            }
            for row in task_templates
        ],
    }


async def _activity_high_water(db: AsyncSession, workspace_id: int | None) -> int:
    stmt = select(func.max(ActivityEvent.id))
    if workspace_id is not None:
        stmt = stmt.where(ActivityEvent.workspace_id == workspace_id)
    return int(await db.scalar(stmt) or 0)


async def _iter_activity(
    db: AsyncSession, *, workspace_id: int | None, high_water: int
) -> AsyncIterator[ActivityEvent]:
    """Activity rows up to the high-water mark, page by page (id cursor)."""
    after = 0
    while after < high_water:
        stmt = select(ActivityEvent).where(ActivityEvent.id > after, ActivityEvent.id <= high_water)
        if workspace_id is not None:
            stmt = stmt.where(ActivityEvent.workspace_id == workspace_id)
        page = await db.scalars(stmt.order_by(ActivityEvent.id).limit(_ACTIVITY_BATCH))
        rows = list(page.all())
        if not rows:
            return
        for row in rows:
            yield row
        after = rows[-1].id


def _activity_record(event: ActivityEvent) -> dict[str, object]:
    return {
        "type": "activity",
        "id": event.id,
        "workspace_id": event.workspace_id,
        "project_id": event.project_id,
        "task_id": event.task_id,
        "actor_id": event.actor_id,
        "verb": event.verb,
        "changes": event.changes,
        "created_at": event.created_at,
    }


async def _workspace_section(
    db: AsyncSession,
    workspace: Workspace,
    counts: dict[str, int],
    *,
    include_activity: bool = True,
) -> AsyncIterator[str]:
    """Workspace metadata, every project archive, then its activity stream.

    An instance export passes ``include_activity=False`` and streams activity
    once at the end: ``activity_event`` has no workspace index, so repeating a
    workspace-filtered scan per workspace would be O(workspaces x activity).
    """
    counts["workspaces"] += 1
    yield _line(await _workspace_record(db, workspace))
    project_templates = list(
        (
            await db.scalars(
                select(ProjectTemplate)
                .where(ProjectTemplate.workspace_id == workspace.id)
                .order_by(ProjectTemplate.id)
            )
        ).all()
    )
    task_templates = list(
        (
            await db.scalars(
                select(TaskTemplate)
                .where(TaskTemplate.workspace_id == workspace.id)
                .order_by(TaskTemplate.id)
            )
        ).all()
    )
    counts["project_templates"] += len(project_templates)
    counts["task_templates"] += len(task_templates)
    yield _line(_template_records(project_templates, task_templates))
    project_ids = list(
        (
            await db.scalars(
                select(Project.id)
                .where(Project.workspace_id == workspace.id, Project.deleted_at.is_(None))
                .order_by(Project.id)
            )
        ).all()
    )
    for project_id in project_ids:
        project = await db.get(Project, project_id)
        if project is None:  # pragma: no cover - deleted between the two queries
            continue
        archive = await _build_export(db, project, "admin", all_time_entries=True)
        counts["projects"] += 1
        counts["tasks"] += len(archive.tasks)
        counts["comments"] += len(archive.comments)
        counts["attachments"] += sum(len(task.attachments) for task in archive.tasks)
        counts["time_entries"] += len(archive.time_entries)
        yield _line(
            {
                "type": "project",
                "workspace_id": workspace.id,
                "archive": archive.model_dump(mode="json"),
            }
        )
    if not include_activity:
        return
    high_water = await _activity_high_water(db, workspace.id)
    async for event in _iter_activity(db, workspace_id=workspace.id, high_water=high_water):
        counts["activity"] += 1
        yield _line(_activity_record(event))


def _header(kind: str) -> dict[str, object]:
    return {
        "type": "header",
        "kind": kind,
        "format_version": WORKSPACE_EXPORT_FORMAT_VERSION,
        "exported_at": utcnow(),
        "app_version": __version__,
    }


def _footer(counts: dict[str, int]) -> dict[str, object]:
    return {"type": "footer", "complete": True, "counts": counts}


async def iter_workspace_export(db: AsyncSession, workspace: Workspace) -> AsyncIterator[str]:
    """Stream one workspace as NDJSON (workspace, project archives, activity).

    Authorization is the caller's: the route requires workspace admin+.
    Each project record embeds the exact project-archive envelope the project
    import accepts, so a consumer can extract one and re-import it.
    """
    counts = {
        "workspaces": 0,
        "projects": 0,
        "tasks": 0,
        "comments": 0,
        "attachments": 0,
        "time_entries": 0,
        "activity": 0,
        "project_templates": 0,
        "task_templates": 0,
    }
    yield _line(_header("workspace"))
    async for line in _workspace_section(db, workspace, counts):
        yield line
    yield _line(_footer(counts))


async def iter_instance_export(db: AsyncSession) -> AsyncIterator[str]:
    """Stream every workspace on the instance as NDJSON (instance admin).

    Workspace sections come first (metadata plus project archives), then one
    global activity pass: the activity table has no workspace index, so this
    keeps the export linear in the number of events instead of scanning the
    table once per workspace.
    """
    counts = {
        "workspaces": 0,
        "projects": 0,
        "tasks": 0,
        "comments": 0,
        "attachments": 0,
        "time_entries": 0,
        "activity": 0,
        "project_templates": 0,
        "task_templates": 0,
    }
    # Captured before streaming so concurrent writes cannot extend the export.
    high_water = await _activity_high_water(db, None)
    yield _line(_header("instance"))
    workspace_ids = list(
        (
            await db.scalars(
                select(Workspace.id).where(Workspace.deleted_at.is_(None)).order_by(Workspace.id)
            )
        ).all()
    )
    for workspace_id in workspace_ids:
        workspace = await db.get(Workspace, workspace_id)
        if workspace is None:  # pragma: no cover - deleted between the two queries
            continue
        async for line in _workspace_section(db, workspace, counts, include_activity=False):
            yield line
    async for event in _iter_activity(db, workspace_id=None, high_water=high_water):
        counts["activity"] += 1
        yield _line(_activity_record(event))
    yield _line(_footer(counts))
